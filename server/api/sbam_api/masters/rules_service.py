"""Rules workspace lifecycle (#1351, epic #1356): approve, reject, history and the Rules list.

A rule is a RULES master entry. Its lifecycle is read from the stored status
(`rule_lifecycle`): Draft (proposed or sample), Active (approved), Retired.

* Approve: Draft -> Active. Reject: Draft or Active -> Retired, with a required reason.
* Each is a new version of the rule (versions are never changed): the Status cell is rewritten
  (`Active` / `Retired`), `Owner / version` is bumped, and a reject stores `retired_reason`. It
  needs `If-Match` (428 missing, 409 stale), like every master write, and is audited as
  RULE_APPROVED / RULE_REJECTED.
* Anything else (approving an Active or Retired rule, rejecting a Retired one) is 409
  INVALID_TRANSITION: nothing is written.
* The tenant comes from the token: another tenant's rule is a 404 like a missing one.
"""

import uuid
from datetime import date

from sbam_contracts.api import ErrorCode
from sbam_contracts.masters import MasterStatus, MasterType
from sbam_contracts.masters_v03 import RulesPayloadV03, rule_skill_refs, status_of
from sbam_contracts.rules_workspace import (
    RuleHistory,
    RuleHistoryEntry,
    RuleLifecycle,
    RuleSummary,
    bump_owner_version,
    parse_owner_version,
    parse_rule_text,
    review_state,
    rule_category,
    rule_family,
    rule_lifecycle,
)
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conflict import conflict_scope
from sbam_api.core.conventions import ApiError, etag, not_found
from sbam_api.masters.models import MasterEntry, MasterEntryVersion
from sbam_api.masters.repository import MasterEntryRepository
from sbam_api.masters.service import _active_project, _correlation, version_conflict

LIFECYCLE_FILTERS = ("draft", "active", "retired", "all")


def _invalid_transition(stable_id: str, now: RuleLifecycle, wanted: str) -> ApiError:
    return ApiError(
        409,
        ErrorCode.INVALID_TRANSITION,
        f"A {now.value} rule can't be {wanted}",
        f"{stable_id} is {now.value}.",
    )


def _rule_for_update(
    repo: MasterEntryRepository, entry_id: uuid.UUID, if_match: str | None
) -> tuple[MasterEntry, MasterEntryVersion, RulesPayloadV03]:
    entry = repo.get_for_update(entry_id)
    if entry is None or entry.master_type != MasterType.RULES.value:
        raise not_found()
    if not if_match:
        raise ApiError(
            428, ErrorCode.PRECONDITION_REQUIRED, "If-Match header required on this write"
        )
    if if_match.strip().removeprefix("W/") != etag(entry.row_version):
        raise version_conflict()
    version = repo.version(entry)
    if version is None:
        raise not_found()
    return entry, version, RulesPayloadV03.model_validate(version.payload)


def _append(
    session: Session,
    user: CurrentUser,
    repo: MasterEntryRepository,
    entry: MasterEntry,
    payload: RulesPayloadV03,
    action: str,
    before: RuleLifecycle,
    note: str = "",
    in_command: bool = False,
) -> tuple[MasterEntry, MasterEntryVersion]:
    """Write `payload` as version n+1, take its status, audit `action`. NO commit."""
    number = entry.current_version + 1
    status = status_of(payload) or MasterStatus.PROPOSED
    with conflict_scope(session, in_command, version_conflict):  # lost the race on (entry, n+1)
        version = repo.add_version(
            MasterEntryVersion(
                entry_id=entry.id,
                version=number,
                payload=payload.model_dump(mode="json"),
                created_by=user.keycloak_sub,
            )
        )
        entry.current_version = number
        entry.status = status.value
        repo.update(entry, entry.row_version)  # a concurrent writer since load -> stale
        record(
            session,
            tenant_id=entry.tenant_id,
            actor_id=str(user.user_id),
            action=action,
            entity_type="master_entry",
            entity_id=str(entry.id),
            before={"lifecycle": before.value},
            after={
                "master_type": entry.master_type,
                "stable_id": entry.stable_id,
                "lifecycle": rule_lifecycle(status).value,
                "project_id": str(entry.project_id) if entry.project_id else None,
                "version": number,
                "version_id": str(version.id),
                "note": note,
            },
            correlation_id=_correlation(),
        )
    return entry, version


def approve(
    session: Session, user: CurrentUser, entry_id: uuid.UUID, if_match: str | None
) -> tuple[MasterEntry, MasterEntryVersion]:
    """Draft -> Active."""
    out = apply_approve(session, user, entry_id, if_match)
    session.commit()
    return out


def apply_approve(
    session: Session,
    user: CurrentUser,
    entry_id: uuid.UUID,
    if_match: str | None,
    in_command: bool = False,
) -> tuple[MasterEntry, MasterEntryVersion]:
    """Draft -> Active, NO commit."""
    repo = MasterEntryRepository(session, user.context())
    entry, _, rule = _rule_for_update(repo, entry_id, if_match)
    now = rule_lifecycle(MasterStatus(entry.status))
    if now is not RuleLifecycle.DRAFT:
        raise _invalid_transition(entry.stable_id, now, "approved")
    approved = rule.model_copy(
        update={
            "record_status": "Active",
            "owner_version": bump_owner_version(rule.owner_version),
            "retired_reason": "",
        }
    )
    return _append(
        session, user, repo, entry, approved, "RULE_APPROVED", now, in_command=in_command
    )


def reject(
    session: Session, user: CurrentUser, entry_id: uuid.UUID, reason: str, if_match: str | None
) -> tuple[MasterEntry, MasterEntryVersion]:
    """Draft or Active -> Retired, with the reason kept on the rule."""
    out = apply_reject(session, user, entry_id, reason, if_match)
    session.commit()
    return out


def apply_reject(
    session: Session,
    user: CurrentUser,
    entry_id: uuid.UUID,
    reason: str,
    if_match: str | None,
    in_command: bool = False,
) -> tuple[MasterEntry, MasterEntryVersion]:
    """Draft or Active -> Retired with the reason kept on the rule, NO commit."""
    repo = MasterEntryRepository(session, user.context())
    entry, _, rule = _rule_for_update(repo, entry_id, if_match)
    now = rule_lifecycle(MasterStatus(entry.status))
    if now is RuleLifecycle.RETIRED:
        raise _invalid_transition(entry.stable_id, now, "rejected")
    rejected = rule.model_copy(
        update={
            "record_status": "Retired",
            "owner_version": bump_owner_version(rule.owner_version),
            "retired_reason": reason.strip(),
        }
    )
    return _append(
        session,
        user,
        repo,
        entry,
        rejected,
        "RULE_REJECTED",
        now,
        reason.strip(),
        in_command=in_command,
    )


def history(session: Session, user: CurrentUser, entry_id: uuid.UUID) -> RuleHistory:
    """Every version of a rule, newest first."""
    repo = MasterEntryRepository(session, user.context())
    entry = repo.get(entry_id)
    if entry is None or entry.master_type != MasterType.RULES.value:
        raise not_found()
    entries = []
    for row in repo.versions(entry):
        rule = RulesPayloadV03.model_validate(row.payload)
        status = status_of(rule) or MasterStatus.PROPOSED
        entries.append(
            RuleHistoryEntry(
                version=row.version,
                at=row.created_at.isoformat(),
                by=row.created_by or "",
                lifecycle=rule_lifecycle(status),
                note=rule.retired_reason,
            )
        )
    return RuleHistory(stable_id=entry.stable_id, entries=entries)


def summary(entry: MasterEntry, version: MasterEntryVersion, today: date) -> RuleSummary:
    """The Rules workspace row of one rule: derived family, category, owner, review state."""
    rule = RulesPayloadV03.model_validate(version.payload)
    owner, number = parse_owner_version(rule.owner_version)
    state, days = review_state(rule.review_date, today)
    return RuleSummary(
        entry_id=entry.id,
        project_id=entry.project_id,
        version=version.version,
        stable_id=entry.stable_id,
        name=parse_rule_text(rule.rule_type_description).name[:4000],
        lifecycle=rule_lifecycle(MasterStatus(entry.status)),
        family=rule_family(rule),
        category=rule_category(rule)[:200],
        owner=owner,
        version_label=number[:200],
        used_by=[ref[:200] for ref in rule_skill_refs(rule)],
        review_state=state,
        review_days=days,
    )


def list_rules(
    session: Session,
    user: CurrentUser,
    project_id: uuid.UUID | None,
    lifecycle: str,
    today: date,
) -> list[RuleSummary]:
    """The rules of a scope (tenant-level, or a project's own), filtered by lifecycle."""
    repo = MasterEntryRepository(session, user.context())
    if project_id is not None:
        _active_project(session, user, project_id)
    entries = repo.of_type(MasterType.RULES.value, project_id)
    versions = repo.current_versions(entries)
    rows = [summary(e, versions[e.id], today) for e in entries if e.id in versions]
    if lifecycle != "all":
        rows = [r for r in rows if r.lifecycle.value.lower() == lifecycle]
    return rows
