"""`extract_sub_skills` (E8.3, TD §10.3-10.4, §13.2): ISATVON pass 2, one Macro Skill's Sub-Skills.

The ProjectPipeline runs it once per Macro Skill, in parallel (bounded). `extract_for_macro` is the
whole step and takes its dependencies as arguments (the SOW step's `SowDeps`; no bundle or embedder
is used), so tests run it with a fake Bifrost. For Macro Skill `inp.macro_skill_id`:

  1. Sub-Skills already stored for the Macro Skill are returned as they are (activity retry): one
     set per Macro Skill, never a second one. After a scope change (E7.2) the Macro Skill starts
     with the Sub-Skills carried over from the previous version; the ones the change touched are
     DRAFT, and each is extracted again on its own (`rework`: its features only), keeping its
     `skill_id`, order and `next`, then validated (VALID / INVALID). The ids returned are the ones
     the build needs: a reused CERTIFIED / FROZEN Sub-Skill is not built again.
  2. The Workflow's SOW version must still be the approved one (`require_approved_sow`).
  3. Context: the Macro Skill, the SOW features its `sow_refs` name (a module id stands for all of
     its features) with the mapping hints of `breakdown_hints`, the next Macro Skill and the
     runtime's library registry.
  4. `sbam-isatvon` answers a `SubSkillExtraction`. Beyond the schema, every feature must be in some
     Sub-Skill's `sow_refs` (`FEATURE_NOT_COVERED`) and every ref must be one of those features
     (`UNKNOWN_SOW_REF`); both are asked again like a schema error (codes and ids only). TD §10.4
     rule findings are asked again too, at most `RULE_REASKS` times, with the position, the code,
     the offending names and one fixed sentence each (`feedback`, #929); what is still wrong
     after that is stored, not refused.
  5. SBAM, not the model, sets the ids: `skill_id` `MSnn.m_<Name>` (m by order from 1, a repeated
     name gets `_2`, `_3`, ...), `macro_category` = the Macro Skill's, and `next` = the following
     Sub-Skill, the last one pointing at the next Macro Skill (null after the last).
  6. A secret value (`v_variables.secrets`) is replaced by `[REDACTED]` before anything is stored,
     also in the `llm_calls` row; the finding (SECRET_VALUE_NOT_ALLOWED) stays.
  7. Each Sub-Skill is validated (`validate_sub_skill`, the build stage's validator), stored DRAFT
     (`extracted`) and moved to VALID or INVALID with its findings, every field kept.
Failures are non-retryable and leave the reason on `workflows.error_reason` (a code and ids):
`FeatureNotCovered` ("MS02_X: feature F-Y-1 not covered") or `SchemaInvalidAfterRetries` once the
re-asks are spent (the Macro Skill then has no Sub-Skill), `LLM_UNAVAILABLE` on the last attempt,
`SowNotApproved`, `ContextTooLarge`, `LlmRequestRejected`. Other Macro Skills keep their rows; the
pipeline records EXTRACTION_FAILED.
"""

import asyncio
import json
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Any, Final

from sbam_api.connections.keys import keyring_from_settings
from sbam_api.core.conventions import ApiError
from sbam_api.core.ids import uuid7
from sbam_api.core.settings import Settings
from sbam_api.db.base import utcnow
from sbam_api.db.repository import TenantContext
from sbam_api.isatvon.models import MacroSkill, SubSkill
from sbam_api.isatvon.repository import MacroSkillRepository, SubSkillRepository
from sbam_api.isatvon.service import require_approved_sow
from sbam_api.knowledge.models import KnowledgeVersion
from sbam_api.llm.models import LlmCall
from sbam_api.state_machine import TransitionCommand, apply_create, apply_transition
from sbam_api.state_machine.service import SYSTEM_ACTOR_ID
from sbam_api.storage.factory import make_backend
from sbam_api.workflows.models import Workflow
from sbam_api.workflows.repository import WorkflowRepository
from sbam_contracts.canonical import sha256_of
from sbam_contracts.isatvon14 import (
    DEFAULT_LIBRARY_REGISTRY,
    FRAMEWORK_VERSION,
    MACRO_CATEGORY,
    RULE_REF,
    SECRET_NAME,
    SECRET_VALUE,
    SKILL_REF,
    validate_sub_skill,
)
from sbam_contracts.isatvon_macros import SubSkillExtraction
from sbam_contracts.masters import MasterType
from sbam_contracts.pipeline import IdsResult, MacroRef
from sbam_contracts.runs import TaskQueue
from sbam_contracts.sow import FeatureItem, SowDocument, breakdown_hints
from sbam_contracts.state_machines import Actor, SubSkillState
from sqlalchemy.orm import Session
from temporalio import activity
from temporalio.exceptions import ApplicationError

from sbam_workers import mirror
from sbam_workers.fenced import fenced_rerun
from sbam_workers.isatvon import feedback
from sbam_workers.isatvon.macros import pinned_masters
from sbam_workers.llm.client import (
    ContextTooLarge,
    LlmClient,
    LlmRequestRejected,
    LlmResult,
    LlmTransportError,
)
from sbam_workers.llm.embed import EmbedMeter, embed, metered
from sbam_workers.llm.reask import SchemaInvalidAfterRetries
from sbam_workers.llm.registry import PromptRegistry
from sbam_workers.llm.store import LlmScope, SqlCallStore
from sbam_workers.llm.trace import LangfuseTracer
from sbam_workers.registry import activity_for
from sbam_workers.settings import WorkerSettings
from sbam_workers.sow.context import RESERVED_TOKENS
from sbam_workers.sow.generate import SowDeps

log = logging.getLogger("sbam_workers.isatvon.sub_skills")

ALIAS: Final = "sbam-isatvon"
PROMPT_ID: Final = "isatvon-sub-skills"
EXTRACT_ATTEMPTS: Final = 3  # ProjectPipeline's PLAN uses the same (a test checks)
RULE_REASKS: Final = 2  # of the re-asks, at most this many are spent on TD §10.4 findings (#929)
NAME_CHARS: Final = 100  # of the name part of `MSnn.m_<Name>`
REDACTED: Final = "[REDACTED]"
REUSED: Final = frozenset({SubSkillState.CERTIFIED.value, SubSkillState.FROZEN.value})
SCHEMA_INVALID: Final = "SchemaInvalidAfterRetries"
FEATURE_NOT_COVERED: Final = "FeatureNotCovered"
SOW_NOT_APPROVED: Final = "SowNotApproved"
LLM_UNAVAILABLE: Final = "LLM_UNAVAILABLE"
_NOT_COVERED = re.compile(r"^features\.(\S+): FEATURE_NOT_COVERED$")
_PREFIX = re.compile(r"^\s*MS\d{1,2}[._]\d+[._\s-]+", re.IGNORECASE)
_NON_WORD = re.compile(r"[^A-Za-z0-9]+")
_SAFE_REF = re.compile(r"^[A-Za-z0-9._-]{1,80}$")


class ExtractionError(Exception):
    def __init__(self, kind: str, reason: str) -> None:
        super().__init__(reason)
        self.kind, self.reason = kind, reason


@dataclass(frozen=True)
class Source:
    """What pass 2 reads for one Macro Skill, loaded in one session."""

    macro_id: uuid.UUID
    workflow_id: uuid.UUID
    macro_category: str
    name: str
    description: str
    next_macro: str | None
    features: list[FeatureItem]
    hints: dict[str, dict[str, Any]]  # feature id -> breakdown hint
    rework: list["Rework"] = field(default_factory=list)  # E7.2: DRAFT rows to extract again
    # the pinned Skills / Rules / Tooling masters: master type -> stable_id -> one-line summary
    masters: dict[str, dict[str, str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Rework:
    """A carried-over Sub-Skill the scope change touched: extracted again, ids kept."""

    id: uuid.UUID
    skill_id: str
    skill_name: str
    next: str | None  # its `next` link, kept
    features: list[FeatureItem]


# --- checks and SBAM's own fields -----------------------------------------------------------------


def check_coverage(
    features: list[FeatureItem], one: bool = False
) -> Callable[[SubSkillExtraction], tuple[str, ...]]:
    """Every feature in some `sow_refs`; every ref one of the Macro Skill's features. `one`: the
    answer replaces a single Sub-Skill (E7.2 rework), so it holds exactly one."""
    ids = [f.id for f in features]

    def check(answer: SubSkillExtraction) -> tuple[str, ...]:
        errors: list[str] = []
        if one and len(answer.sub_skills) != 1:
            errors.append("sub_skills: EXPECTED_ONE")
        covered: set[str] = set()
        for i, proposal in enumerate(answer.sub_skills):
            for j, ref in enumerate(proposal.sow_refs):
                if ref in ids:
                    covered.add(ref)
                else:
                    shown = ref if _SAFE_REF.match(ref) else "<id>"
                    errors.append(f"sub_skills.{i}.sow_refs.{j}: UNKNOWN_SOW_REF {shown}")
        errors += [f"features.{f}: FEATURE_NOT_COVERED" for f in ids if f not in covered]
        return tuple(dict.fromkeys(errors))

    return check


def check_rules(
    src: "Source", budget: int = RULE_REASKS
) -> Callable[[SubSkillExtraction], tuple[str, ...]]:
    """#929: the answer's Sub-Skills, finished the way they are stored, go through the build's
    validator; its findings go back to the model as lines of code, position and names (`feedback`),
    at most `budget` times. After that the answer is taken as it is and stored INVALID with its
    findings, as before, so an FDE can still edit it. Secret findings are never asked again."""
    left = [budget]

    def check(answer: SubSkillExtraction) -> tuple[str, ...]:
        if left[0] <= 0:
            return ()
        raws = finish(src, answer)
        found = [
            [
                f.model_dump(mode="json")
                for f in validate_sub_skill(
                    raw,
                    macro_category=src.macro_category,
                    library_registry=DEFAULT_LIBRARY_REGISTRY,
                )
            ]
            for raw in raws
        ]
        out = feedback.lines(raws, found)
        if out:
            left[0] -= 1
        return tuple(out)

    return check


# One line per master entry, as the model reads it; a payload's long fields are cut.
_SUMMARY: Final = {
    MasterType.SKILLS: ("skill", "instruction", "tech_stack", "outcome"),
    MasterType.RULES: ("rule_type_description", "mapping_enforcement"),
    MasterType.TOOLING: ("tool_name", "category", "record_type", "bullm_badge"),
}


def _masters(
    session: Session, ctx: TenantContext, kv: KnowledgeVersion | None
) -> dict[str, dict[str, str]]:
    """The Skills, Rules and Tooling masters the knowledge version pinned, filtered like pass 1's
    Agents, as `type -> id -> summary`. Pass 2 used none of them before: `skill_ref` and
    `rule_refs` were guessed ids and `action_tool` free text."""
    patterns = {MasterType.SKILLS: SKILL_REF, MasterType.RULES: RULE_REF, MasterType.TOOLING: None}
    out: dict[str, dict[str, str]] = {}
    for kind, pattern in patterns.items():
        entries = pinned_masters(session, ctx, kv, kind, pattern)
        if entries:
            out[kind.value] = {
                sid: "; ".join(
                    f"{k}: {' '.join(str(p[k]).split())[:160]}" for k in _SUMMARY[kind] if p.get(k)
                )
                for sid, p in entries.items()
            }
    return out


def check_master_refs(src: "Source") -> Callable[[SubSkillExtraction], tuple[str, ...]]:
    """`skill_ref` and every `rule_refs` id name an entry of the `masters` block (or are empty):
    an id that is not there is an invented reference, re-asked with the ids that exist."""
    skills = set(src.masters.get(MasterType.SKILLS.value, {}))
    rules = set(src.masters.get(MasterType.RULES.value, {}))

    def check(answer: SubSkillExtraction) -> tuple[str, ...]:
        errors: list[str] = []
        for i, proposal in enumerate(answer.sub_skills):
            meta = proposal.sub_skill.skill_metadata
            path = f"sub_skills.{i}.sub_skill.skill_metadata"
            if meta.skill_ref is not None and meta.skill_ref not in skills:
                known = ", ".join(sorted(skills)) or "none: leave skill_ref null"
                errors.append(f"{path}.skill_ref: UNKNOWN_SKILL_REF (Skills master ids: {known})")
            for j, ref in enumerate(meta.rule_refs):
                if ref not in rules:
                    known = ", ".join(sorted(rules)) or "none: leave rule_refs []"
                    errors.append(
                        f"{path}.rule_refs.{j}: UNKNOWN_RULE_REF (Rules master ids: {known})"
                    )
        return tuple(dict.fromkeys(errors))

    return check


def skill_ids(macro_category: str, names: list[str]) -> list[str]:
    """`MSnn.m_<Name>` for each name in order: m from 1, other characters turned into `_`, a
    leading `MSnn.m_` the model wrote dropped, a repeated name suffixed `_2`, `_3`, ..."""
    match = MACRO_CATEGORY.match(macro_category)
    nn = match.group(1) if match else "00"
    seen: dict[str, int] = {}
    out: list[str] = []
    for m, name in enumerate(names, start=1):
        word = _NON_WORD.sub("_", _PREFIX.sub("", name)).strip("_")[:NAME_CHARS].rstrip("_")
        word = word or "Skill"
        seen[word.casefold()] = seen.get(word.casefold(), 0) + 1
        if seen[word.casefold()] > 1:
            word = f"{word}_{seen[word.casefold()]}"
        out.append(f"MS{nn}.{m}_{word}")
    return out


def redact_secrets(raw: dict[str, Any]) -> bool:
    """Replace secret values in `isatvon_definition.v_variables.secrets` in place; True if any."""
    variables = raw.get("isatvon_definition", {}).get("v_variables", {})
    secrets = variables.get("secrets")
    if not isinstance(secrets, list):
        return False
    found = False
    for k, secret in enumerate(secrets):
        if not isinstance(secret, str):
            continue
        if SECRET_VALUE.search(secret) or not SECRET_NAME.match(secret):
            secrets[k] = REDACTED
            found = True
    return found


def finish(src: Source, answer: SubSkillExtraction) -> list[dict[str, Any]]:
    """The model's Sub-Skills with SBAM's ids and `next` chain, secrets redacted (JSON dicts)."""
    names = [p.sub_skill.skill_metadata.skill_name for p in answer.sub_skills]
    ids = skill_ids(src.macro_category, names)
    out: list[dict[str, Any]] = []
    for k, proposal in enumerate(answer.sub_skills):
        raw = proposal.sub_skill.model_dump(mode="json", exclude_unset=True)  # as answered
        raw["skill_metadata"]["skill_id"] = ids[k]
        raw["skill_metadata"]["macro_category"] = src.macro_category
        if names.count(names[k]) > 1:
            raw["skill_metadata"]["skill_name"] = f"{names[k]} ({names[: k + 1].count(names[k])})"
        following = ids[k + 1] if k + 1 < len(ids) else src.next_macro
        raw["isatvon_definition"]["n_notification"]["next"] = following
        redact_secrets(raw)
        out.append(raw)
    return out


def _uncovered(attempts: SchemaInvalidAfterRetries) -> list[str]:
    """The features the last answer left uncovered, if that is all that was wrong with it."""
    last = attempts.attempts[-1].errors if attempts.attempts else ()
    found = [m.group(1) for e in last if (m := _NOT_COVERED.match(e))]
    return found if found and len(found) == len(last) else []


# --- the step -------------------------------------------------------------------------------------


def _ctx(inp: MacroRef) -> TenantContext:
    return TenantContext(inp.tenant_id, inp.project_id)


def _features(sow: SowDocument, refs: list[str]) -> list[FeatureItem]:
    """The features a Macro Skill's `sow_refs` name, in SOW order (a module id: all of its)."""
    modules = {m.id for m in sow.modules}
    wanted: set[str] = set()
    for ref in refs:
        wanted |= {f.id for f in sow.features_of(ref)} if ref in modules else {ref}
    return [f for f in sow.features if f.id in wanted]


def _load(deps: SowDeps, inp: MacroRef, reuse_stored: bool = True) -> Source | list[uuid.UUID]:
    """The stored Sub-Skills' ids (unless `reuse_stored` is off, a regeneration), or what pass 2
    reads (raising when it may not run)."""
    ctx = _ctx(inp)
    with deps.sessions() as session:
        macros = MacroSkillRepository(session, ctx)
        macro: MacroSkill | None = macros.get(inp.macro_skill_id)
        workflow: Workflow | None = WorkflowRepository(session, ctx).get(inp.workflow_id)
        if macro is None or workflow is None or macro.workflow_id != workflow.id:
            raise ApplicationError("no such Macro Skill", type="MacroNotFound", non_retryable=True)
        stored = SubSkillRepository(session, ctx).of_macro(macro.id)
        drafts = [r for r in stored if r.state == SubSkillState.DRAFT.value] if reuse_stored else []
        if stored and reuse_stored and not drafts:
            return to_build(stored)
        try:
            version = require_approved_sow(session, ctx, workflow)
        except ApiError:
            raise ExtractionError(SOW_NOT_APPROVED, "SOW_NOT_APPROVED") from None
        sow = SowDocument.model_validate(version.structured)
        rework = [
            Rework(
                r.id,
                r.skill_id,
                r.skill_name,
                r.isatvon.get("isatvon_definition", {}).get("n_notification", {}).get("next"),
                _features(sow, list(r.sow_refs)),
            )
            for r in drafts
        ]
        siblings = macros.of_workflow(workflow.id)
        later = [m for m in siblings if m.order > macro.order]
        hints = {h["feature_id"]: h for m in breakdown_hints(sow) for h in m["sub_skills"]}
        kv = session.get(KnowledgeVersion, version.knowledge_version_id)
        masters = _masters(session, ctx, kv)
        return Source(
            macro.id,
            workflow.id,
            macro.macro_category,
            macro.name,
            macro.description,
            later[0].macro_category if later else None,
            _features(sow, list(macro.sow_refs)),
            hints,
            rework,
            masters,
        )


def to_build(rows: list[SubSkill]) -> list[uuid.UUID]:
    """The Sub-Skills the build needs: all but the ones reused as they are (E7.2)."""
    return [r.id for r in rows if r.state not in REUSED]


def _blocks(src: Source) -> dict[str, str]:
    macro = {
        "macro_category": src.macro_category,
        "name": src.name,
        "description": src.description,
    }
    features = [
        {**f.model_dump(mode="json", exclude={"citations"}), "hints": src.hints.get(f.id, {})}
        for f in src.features
    ]
    return {
        "macro": json.dumps(macro, sort_keys=True),
        "features": json.dumps(features, sort_keys=True),
        "next_macro": src.next_macro or "none",
        "libraries": "\n".join(sorted(DEFAULT_LIBRARY_REGISTRY)),
        "masters": "\n".join(
            f"{kind} {sid}: {line}"
            for kind, entries in sorted(src.masters.items())
            for sid, line in sorted(entries.items())
        )
        or "(none)",
    }


def _store(
    deps: SowDeps,
    inp: MacroRef,
    src: Source,
    answer: SubSkillExtraction,
    llm_call_id: uuid.UUID | None,
) -> list[uuid.UUID]:
    ctx = _ctx(inp)
    finished = finish(src, answer)

    def business(session: Session) -> list[uuid.UUID]:
        rows: list[SubSkill] = []
        for k, (raw, proposal) in enumerate(zip(finished, answer.sub_skills, strict=True)):
            findings = validate_sub_skill(
                raw, macro_category=src.macro_category, library_registry=DEFAULT_LIBRARY_REGISTRY
            )
            row = SubSkill(
                id=uuid7(),
                macro_skill_id=src.macro_id,
                workflow_id=src.workflow_id,
                skill_id=raw["skill_metadata"]["skill_id"],
                skill_name=raw["skill_metadata"]["skill_name"],
                order=k + 1,
                isatvon=raw,
                isatvon_framework_version=FRAMEWORK_VERSION,
                sow_refs=list(dict.fromkeys(proposal.sow_refs)),
                validation_errors=[f.model_dump(mode="json") for f in findings],
                content_sha256=sha256_of(raw).removeprefix("sha256:"),
                validated_at=None if findings else utcnow(),
                created_by="SYSTEM",
            )
            key = f"{inp.run_id}:extract_sub_skills:{src.macro_id}:{k + 1}"
            apply_create(
                session,
                ctx,
                row,
                event="extracted",
                actor=Actor.SYSTEM,
                actor_id=SYSTEM_ACTOR_ID,
                correlation_id=inp.correlation_id,
                idempotency_key=key,
            )
            apply_transition(
                session,
                ctx,
                TransitionCommand(
                    model=SubSkill,
                    entity_id=row.id,
                    event="validation_failed" if findings else "validation_passed",
                    actor=Actor.SYSTEM,
                    actor_id=SYSTEM_ACTOR_ID,
                    correlation_id=inp.correlation_id,
                    idempotency_key=f"{key}:validated",
                ),
            )
            rows.append(row)
        if llm_call_id is not None:
            _redact_call(session, llm_call_id)
        session.commit()
        return [r.id for r in rows]

    return fenced_rerun(
        deps.sessions,
        inp.tenant_id,
        inp.run_id,
        f"extract_sub_skills:{inp.macro_skill_id}",
        [str(inp.macro_skill_id)],
        business,
    )


def _redact_call(session: Session, llm_call_id: uuid.UUID) -> None:
    """The `llm_calls` row keeps the model's answer: no secret value may stay in it either."""
    call = session.get(LlmCall, llm_call_id)
    if call is None or not isinstance(call.output, dict):
        return
    output = json.loads(json.dumps(call.output))
    changed = False
    for proposal in output.get("sub_skills", []):
        if isinstance(proposal, dict) and isinstance(proposal.get("sub_skill"), dict):
            changed |= redact_secrets(proposal["sub_skill"])
    if changed:
        call.output = output


def _failed(deps: SowDeps, inp: MacroRef, kind: str, reason: str) -> ApplicationError:
    def business(session: Session) -> None:
        WorkflowRepository(session, _ctx(inp)).set_error_reason(inp.workflow_id, reason)
        session.commit()

    fenced_rerun(
        deps.sessions,
        inp.tenant_id,
        inp.run_id,
        f"extract_sub_skills_failed:{inp.macro_skill_id}",
        [kind, reason],
        business,
    )
    log.warning(
        "sub-skill extraction failed",
        extra={
            "tenant_id": str(inp.tenant_id),
            "project_id": str(inp.project_id),
            "workflow_id": str(inp.workflow_id),
            "macro_skill_id": str(inp.macro_skill_id),
            "type": kind,
            "reason": reason,
        },
    )
    return ApplicationError(reason, type=kind, non_retryable=True)


async def ask_sub_skills(
    deps: SowDeps,
    inp: MacroRef,
    scope: LlmScope,
    src: Source,
    extra_blocks: dict[str, str] | None = None,
    *,
    one: bool = False,
    what: str | None = None,
) -> LlmResult[SubSkillExtraction]:
    """One `sbam-isatvon` answer for the Macro Skill (`extra_blocks`: a regeneration's hint and
    context, or an E7.2 rework, which answers `one` Sub-Skill). A failure is left on the Workflow
    (as `what`, default the Macro Skill) and raised non-retryable (see the docstring)."""
    what = what or src.macro_category
    coverage, rules = check_coverage(src.features, one=one), check_rules(src)
    refs = check_master_refs(src)

    def validate(answer: SubSkillExtraction) -> tuple[str, ...]:
        return coverage(answer) or refs(answer) or rules(answer)

    try:
        return await deps.llm.run(
            ALIAS,
            PROMPT_ID,
            SubSkillExtraction,
            {**_blocks(src), **(extra_blocks or {})},
            scope,
            validate=validate,
            subject={"macro_skill_id": str(src.macro_id), "macro_category": src.macro_category},
        )
    except SchemaInvalidAfterRetries as exc:
        missing = _uncovered(exc)
        if missing:
            reason = f"{what}: feature {', '.join(missing)} not covered"
            raise await asyncio.to_thread(_failed, deps, inp, FEATURE_NOT_COVERED, reason) from None
        reason = f"{what}: SCHEMA_INVALID after {len(exc.attempts)}"
        raise await asyncio.to_thread(_failed, deps, inp, SCHEMA_INVALID, reason) from None
    except (ContextTooLarge, LlmRequestRejected) as exc:
        kind = type(exc).__name__
        reason = f"{what}: {kind}"
        raise await asyncio.to_thread(_failed, deps, inp, kind, reason) from None
    except LlmTransportError:
        if scope.attempt < deps.attempts:
            raise
        reason = f"{what}: {LLM_UNAVAILABLE}"
        raise await asyncio.to_thread(_failed, deps, inp, LLM_UNAVAILABLE, reason) from None


def _store_rework(
    deps: SowDeps,
    inp: MacroRef,
    src: Source,
    rework: Rework,
    answer: SubSkillExtraction,
    llm_call_id: uuid.UUID | None,
) -> None:
    """The re-extracted content on the DRAFT row: ids, order and `next` kept, then validated."""
    ctx = _ctx(inp)
    (proposal,) = answer.sub_skills
    raw = proposal.sub_skill.model_dump(mode="json", exclude_unset=True)
    raw["skill_metadata"]["skill_id"] = rework.skill_id
    raw["skill_metadata"]["skill_name"] = rework.skill_name
    raw["skill_metadata"]["macro_category"] = src.macro_category
    raw["isatvon_definition"]["n_notification"]["next"] = rework.next
    redact_secrets(raw)
    findings = validate_sub_skill(
        raw, macro_category=src.macro_category, library_registry=DEFAULT_LIBRARY_REGISTRY
    )

    def business(session: Session) -> None:
        row = SubSkillRepository(session, ctx).get_for_update(rework.id)
        if row is None or row.state != SubSkillState.DRAFT.value:
            return  # already done by an earlier attempt
        row.isatvon = raw
        row.sow_refs = list(dict.fromkeys(proposal.sow_refs))
        row.validation_errors = [f.model_dump(mode="json") for f in findings]
        row.content_sha256 = sha256_of(raw).removeprefix("sha256:")
        apply_transition(
            session,
            ctx,
            TransitionCommand(
                model=SubSkill,
                entity_id=row.id,
                event="validation_failed" if findings else "validation_passed",
                actor=Actor.SYSTEM,
                actor_id=SYSTEM_ACTOR_ID,
                correlation_id=inp.correlation_id,
                idempotency_key=f"{inp.run_id}:rework:{row.id}",
            ),
        )
        if llm_call_id is not None:
            _redact_call(session, llm_call_id)
        session.commit()

    fenced_rerun(
        deps.sessions,
        inp.tenant_id,
        inp.run_id,
        f"rework:{inp.macro_skill_id}:{rework.id}",
        [str(rework.id)],
        business,
    )


def _ids_to_build(deps: SowDeps, inp: MacroRef) -> list[uuid.UUID]:
    with deps.sessions() as session:
        return to_build(SubSkillRepository(session, _ctx(inp)).of_macro(inp.macro_skill_id))


async def _rework(deps: SowDeps, inp: MacroRef, scope: LlmScope, src: Source) -> list[uuid.UUID]:
    """E7.2: each DRAFT Sub-Skill a scope change left extracted again, one model call each."""
    for rework in src.rework:
        one = replace(src, features=rework.features)
        # Its own replay key: several model calls run in this one activity attempt.
        own = replace(scope, activity_id=f"{scope.activity_id}#rework:{rework.id}")
        target = json.dumps({"skill_id": rework.skill_id, "skill_name": rework.skill_name})
        result = await ask_sub_skills(
            deps,
            inp,
            own,
            one,
            {"rework": target},
            one=True,
            what=f"{src.macro_category} {rework.skill_id}",
        )
        await asyncio.to_thread(
            _store_rework, deps, inp, src, rework, result.output, result.llm_call_id
        )
    log.info(
        "sub-skills extracted again",
        extra={
            "tenant_id": str(inp.tenant_id),
            "project_id": str(inp.project_id),
            "workflow_id": str(inp.workflow_id),
            "macro_skill_id": str(inp.macro_skill_id),
            "reworked": len(src.rework),
        },
    )
    return await asyncio.to_thread(_ids_to_build, deps, inp)


async def extract_for_macro(deps: SowDeps, inp: MacroRef, scope: LlmScope) -> list[uuid.UUID]:
    """The ids of the Macro Skill's Sub-Skills the build needs; see the module docstring."""
    try:
        loaded = await asyncio.to_thread(_load, deps, inp)
    except ExtractionError as exc:
        raise await asyncio.to_thread(_failed, deps, inp, exc.kind, exc.reason) from None
    if isinstance(loaded, list):
        return loaded
    src = loaded
    if src.rework:
        return await _rework(deps, inp, scope, src)
    result = await ask_sub_skills(deps, inp, scope, src)
    ids = await asyncio.to_thread(_store, deps, inp, src, result.output, result.llm_call_id)
    log.info(
        "sub-skills extracted",
        extra={
            "tenant_id": str(inp.tenant_id),
            "project_id": str(inp.project_id),
            "workflow_id": str(inp.workflow_id),
            "macro_skill_id": str(inp.macro_skill_id),
            "sub_skills": len(ids),
            "features": len(src.features),
            "llm_attempts": result.attempts,
        },
    )
    return ids


# --- the activity ---------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _deps() -> SowDeps:
    settings = WorkerSettings()  # type: ignore[call-arg]  # values from the env
    sessions = mirror.sessions()

    async def embed_texts(texts: list[str]) -> list[list[float]]:
        return await embed(settings, texts)

    return SowDeps(
        sessions=sessions,
        storage=make_backend(settings),
        llm=LlmClient(settings, PromptRegistry(), SqlCallStore(sessions), LangfuseTracer(settings)),
        embed=embed_texts,
        budget_tokens=settings.llm_max_context_tokens - RESERVED_TOKENS,
        keyring=keyring_from_settings(Settings()),  # type: ignore[call-arg]  # values from the env
        attempts=EXTRACT_ATTEMPTS,
    )


@activity_for(TaskQueue.LLM)
@activity.defn(name="extract_sub_skills")
async def extract_sub_skills(inp: MacroRef) -> IdsResult:
    """The Macro Skill's Sub-Skill ids, in order (pass 2)."""
    info = activity.info()
    scope = LlmScope(
        tenant_id=inp.tenant_id,
        project_id=inp.project_id,
        correlation_id=inp.correlation_id,
        temporal_workflow_id=info.workflow_id or "",
        # the run id: a second run of this workflow id restarts activity ids at 1, and the replay
        # key alone would hand it the first run's answer (#930); a retry in a run still replays
        activity_id=f"{info.workflow_run_id}:{info.activity_id}",
        attempt=info.attempt,
    )
    deps = _deps()
    with metered(EmbedMeter.of(deps.llm, scope)):  # #1124: ranking embeddings are recorded
        return IdsResult(ids=await extract_for_macro(deps, inp, scope))
