"""Rules review, duplicates and hygiene (#1352, epic #1356).

Everything here is computed per request from the scope's current rules (tenant rules, plus a
project's own when `project_id` is given); nothing is cached or stored, except a dismissed
duplicate pair, which is an audit row (`RULE_DUPLICATE_DISMISSED`) and read back from there.

* Review: the drafts, oldest first, each with its near-duplicates among the live rules (Jaccard
  >= 0.8 on the prototype's tokens) and two checks (has a source, has a review date).
* Merge: a draft that repeats a live rule is retired as "Merged into <id>" (a new version, If-Match,
  audited RULE_MERGED). Only a draft can be merged, and only into another live rule of the scope.
* Hygiene: due for review (overdue or due within 30 days), possible duplicates, never used (no
  skill ref), no source or owner, and dangling references: a skill or organisation a rule names
  that no master of the scope holds.
* Counts: the status chips and the nav badge.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import date
from itertools import combinations

from sbam_contracts.api import ErrorCode, FieldError
from sbam_contracts.masters import MasterStatus, MasterType
from sbam_contracts.masters_v03 import RulesPayloadV03, rule_org_ids, rule_skill_refs
from sbam_contracts.rules_workspace import (
    DUPLICATE_THRESHOLD,
    DanglingRef,
    DuplicateCandidate,
    DuplicatePair,
    ReviewItem,
    ReviewState,
    RuleCounts,
    RuleHygiene,
    RuleLifecycle,
    RuleReview,
    RuleSummary,
    bump_owner_version,
    parse_owner_version,
    rule_lifecycle,
    rule_sim_text,
    sim_tokens,
    similarity,
)
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record, search
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError, not_found
from sbam_api.masters.models import MasterEntry, MasterEntryVersion
from sbam_api.masters.repository import MasterEntryRepository
from sbam_api.masters.rules_service import (
    _append,
    _invalid_transition,
    _rule_for_update,
    summary,
)
from sbam_api.masters.service import _active_project, _correlation

DISMISSED: str = "RULE_DUPLICATE_DISMISSED"
MAX_DISMISSED: int = 10_000  # kept-both pairs read back per request


@dataclass(frozen=True)
class _Rule:
    entry: MasterEntry
    payload: RulesPayloadV03
    row: RuleSummary
    tokens: frozenset[str]


def _rules(
    session: Session, user: CurrentUser, project_id: uuid.UUID | None, today: date
) -> list[_Rule]:
    repo = MasterEntryRepository(session, user.context())
    if project_id is not None:
        _active_project(session, user, project_id)
    entries = repo.of_type(MasterType.RULES.value, project_id)
    versions: dict[uuid.UUID, MasterEntryVersion] = repo.current_versions(entries)
    out = []
    for e in entries:
        if e.id not in versions:
            continue
        payload = RulesPayloadV03.model_validate(versions[e.id].payload)
        out.append(
            _Rule(e, payload, summary(e, versions[e.id], today), sim_tokens(rule_sim_text(payload)))
        )
    return out


def _pair(a: str, b: str) -> tuple[str, str]:
    x, y = sorted((a, b))
    return x, y


def _dismissed(session: Session, user: CurrentUser) -> set[tuple[str, str]]:
    rows = search(
        session, user.context().tenant_id, entity_type="rule_duplicate", limit=MAX_DISMISSED
    )
    pairs = set()
    for row in rows:
        if row.action != DISMISSED:
            continue
        pair = (row.after or {}).get("pair") or []
        if len(pair) == 2:
            pairs.add(_pair(str(pair[0]), str(pair[1])))
    return pairs


def _live(rules: list[_Rule]) -> list[_Rule]:
    return [r for r in rules if r.row.lifecycle is not RuleLifecycle.RETIRED]


def _duplicates(rules: list[_Rule], dismissed: set[tuple[str, str]]) -> list[DuplicatePair]:
    out = []
    for a, b in combinations(_live(rules), 2):
        pct = similarity(a.tokens, b.tokens)
        if pct >= DUPLICATE_THRESHOLD and _pair(a.row.stable_id, b.row.stable_id) not in dismissed:
            out.append(
                DuplicatePair(a=a.row.stable_id, b=b.row.stable_id, similarity=round(pct, 4))
            )
    return sorted(out, key=lambda p: (-p.similarity, p.a, p.b))


# --- review ---------------------------------------------------------------------------------------


def _has_source(rule: RulesPayloadV03) -> bool:
    return bool(rule.source_link.strip() or rule.source_evidence.strip())


def review(
    session: Session, user: CurrentUser, project_id: uuid.UUID | None, today: date
) -> RuleReview:
    rules = _rules(session, user, project_id, today)
    dismissed = _dismissed(session, user)
    live = _live(rules)
    drafts = sorted(
        (r for r in rules if r.row.lifecycle is RuleLifecycle.DRAFT),
        key=lambda r: (r.entry.created_at, r.row.stable_id),
    )
    items = []
    for draft in drafts:
        candidates = []
        for other in live:
            if other.entry.id == draft.entry.id:
                continue
            pct = similarity(draft.tokens, other.tokens)
            pair = _pair(draft.row.stable_id, other.row.stable_id)
            if pct >= DUPLICATE_THRESHOLD and pair not in dismissed:
                candidates.append(
                    DuplicateCandidate(
                        stable_id=other.row.stable_id, name=other.row.name, similarity=round(pct, 4)
                    )
                )
        candidates.sort(key=lambda c: (-c.similarity, c.stable_id))
        items.append(
            ReviewItem(
                rule=draft.row,
                duplicates=candidates,
                has_source=_has_source(draft.payload),
                has_review_date=draft.row.review_state is not ReviewState.NONE,
            )
        )
    return RuleReview(items=items)


def merge(
    session: Session,
    user: CurrentUser,
    entry_id: uuid.UUID,
    into: str,
    if_match: str | None,
) -> tuple[MasterEntry, MasterEntryVersion]:
    """Retire a draft as merged into another live rule of its scope."""
    out = apply_merge(session, user, entry_id, into, if_match)
    session.commit()
    return out


def apply_merge(
    session: Session,
    user: CurrentUser,
    entry_id: uuid.UUID,
    into: str,
    if_match: str | None,
    in_command: bool = False,
) -> tuple[MasterEntry, MasterEntryVersion]:
    """Retire a draft as merged into another live rule of its scope, NO commit."""
    repo = MasterEntryRepository(session, user.context())
    entry, _, rule = _rule_for_update(repo, entry_id, if_match)
    now = rule_lifecycle(MasterStatus(entry.status))
    if now is not RuleLifecycle.DRAFT:
        raise _invalid_transition(entry.stable_id, now, "merged")
    target_id = into.strip().upper()
    scope = repo.of_type(MasterType.RULES.value, entry.project_id)
    target = next((e for e in scope if e.stable_id == target_id), None)
    if target is None or target.id == entry.id or target.status == MasterStatus.RETIRED.value:
        raise ApiError(
            422,
            ErrorCode.VALIDATION_ERROR,
            "Merge target is not a live rule of this scope",
            errors=[FieldError(path="into", message=f"{target_id} can't take this merge")],
        )
    reason = f"Merged into {target.stable_id}"
    merged = rule.model_copy(
        update={
            "record_status": "Retired",
            "owner_version": bump_owner_version(rule.owner_version),
            "retired_reason": reason,
        }
    )
    return _append(
        session, user, repo, entry, merged, "RULE_MERGED", now, reason, in_command=in_command
    )


def dismiss(session: Session, user: CurrentUser, a: str, b: str) -> None:
    """Keep both rules of a near-duplicate pair: never shown as duplicates again."""
    if apply_dismiss(session, user, a, b):
        session.commit()


def apply_dismiss(session: Session, user: CurrentUser, a: str, b: str) -> bool:
    """The dismissal's audit row, NO commit; False when the pair was already dismissed."""
    repo = MasterEntryRepository(session, user.context())
    ids = {e.stable_id for e in repo.all_of_type(MasterType.RULES.value)}
    x, y = _pair(a.strip().upper(), b.strip().upper())
    if x == y or x not in ids or y not in ids:
        raise not_found()
    if (x, y) in _dismissed(session, user):
        return False
    record(
        session,
        tenant_id=user.context().tenant_id,
        actor_id=str(user.user_id),
        action=DISMISSED,
        entity_type="rule_duplicate",
        entity_id=f"{x}|{y}",
        after={"pair": [x, y]},
        correlation_id=_correlation(),
    )
    return True


# --- hygiene and counts ---------------------------------------------------------------------------


def _norm_id(ref: str) -> str:
    """`SK-03` and `SK-3` are the same id; a dotted sub-skill keeps its own number."""
    head, _, sub = ref.strip().upper().partition(".")
    match = re.fullmatch(r"([A-Z]+(?:-[A-Z]+)*-)0*(\d+)", head)
    base = f"{match.group(1)}{int(match.group(2))}" if match else head
    return f"{base}.{int(sub)}" if sub.isdigit() else (f"{base}.{sub}" if sub else base)


def _dangling(
    session: Session, user: CurrentUser, project_id: uuid.UUID | None, rules: list[_Rule]
) -> list[DanglingRef]:
    repo = MasterEntryRepository(session, user.context())
    skills = {_norm_id(e.stable_id) for e in repo.of_type(MasterType.SKILLS.value, project_id)}
    orgs = {e.stable_id.upper() for e in repo.of_type(MasterType.ORGANIZATION.value, project_id)}
    out = []
    for r in _live(rules):
        for ref in rule_skill_refs(r.payload):
            norm = _norm_id(ref)
            if norm not in skills and norm.split(".")[0] not in skills:
                out.append(DanglingRef(stable_id=r.row.stable_id, kind="skill", ref=ref[:200]))
        for org in rule_org_ids(r.payload):
            if org.upper() not in orgs:
                out.append(
                    DanglingRef(stable_id=r.row.stable_id, kind="organization", ref=org[:200])
                )
    return out


def hygiene(
    session: Session, user: CurrentUser, project_id: uuid.UUID | None, today: date
) -> RuleHygiene:
    rules = _rules(session, user, project_id, today)
    live = _live(rules)
    due = sorted(
        (r.row for r in live if r.row.review_state in (ReviewState.OVERDUE, ReviewState.DUE_SOON)),
        key=lambda s: (s.review_days or 0, s.stable_id),
    )
    never_used = [r.row for r in live if not r.row.used_by]
    orphans = [
        r.row
        for r in live
        if not _has_source(r.payload) or not parse_owner_version(r.payload.owner_version)[0]
    ]
    return RuleHygiene(
        due_for_review=due,
        duplicates=_duplicates(rules, _dismissed(session, user)),
        never_used=never_used,
        no_source_or_owner=orphans,
        dangling=_dangling(session, user, project_id, rules),
    )


def counts(
    session: Session, user: CurrentUser, project_id: uuid.UUID | None, today: date
) -> RuleCounts:
    h = hygiene(session, user, project_id, today)
    rows = [r.row for r in _rules(session, user, project_id, today)]
    by = {lc: sum(1 for r in rows if r.lifecycle is lc) for lc in RuleLifecycle}
    issues = (
        len(h.due_for_review) + len(h.duplicates) + len(h.never_used) + len(h.no_source_or_owner)
    )
    return RuleCounts(
        draft=by[RuleLifecycle.DRAFT],
        active=by[RuleLifecycle.ACTIVE],
        retired=by[RuleLifecycle.RETIRED],
        hygiene_issues=issues,
    )
