"""`generate_sow` (E6.2, TD §10.6, §13.2): the project's SOW from its OKF bundle via `sbam-sow`.

`generate_version` is the whole step and takes its dependencies as arguments, so tests run it with
a fake Bifrost and a temp-dir storage; the activity only builds the real ones. For run `inp`
(`ref_id` = the READY knowledge version):

  1. a version this run already wrote is returned as it is (a retry never calls the model again,
     T10); one that failed fails again, non-retryable;
  2. the bundle is read hash-verified, and `bundle.json` must match the version's `okf_sha256`;
  3. the context is the whole bundle when it fits, else a ranked selection per section (FULL /
     RANKED, `sow/context.py`); how it was chosen goes to `llm_calls.context_manifest`;
  4. `sbam-sow` answers a `SowDocument`. Beyond the schema, every citation must name a chunk or
     entity that was sent, with its document version (`UNKNOWN_CITATION`); a failed check is
     re-asked like a schema error, with codes and ids only;
  5. SBAM, not the model, numbers the features (`F-<module>-<n>`, in module order) and copies each
     citation's location from the bundle;
  6. the version is stored GENERATED with its canonical sha256 and the `llm_calls` row it came from.
  The FDE's goal for the project (#720), when set, is one more data block, read as it is at
  generation time; its sha256 goes to the context manifest.
Re-asks exhausted: the version is stored GENERATION_FAILED (`SCHEMA_INVALID`) and the activity
fails non-retryable (`SchemaInvalidAfterRetries`), so the pipeline goes to SOW_GENERATION_FAILED.
Bifrost down: retryable until the last attempt, which stores `LLM_UNAVAILABLE`; a request Bifrost
refuses (4xx) or a context over the model's limit fail at once (`LLM_REJECTED`,
`CONTEXT_TOO_LARGE`). The knowledge version is never touched. Logs carry ids and counts only.
"""

import asyncio
import hashlib
import logging
import re
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Final

from sbam_api.connections.crypto import KeyRing
from sbam_api.connections.keys import keyring_from_settings
from sbam_api.core.settings import Settings
from sbam_api.db.repository import TenantContext
from sbam_api.knowledge.graph import load
from sbam_api.knowledge.models import KnowledgeVersion
from sbam_api.knowledge.repository import KnowledgeVersionRepository
from sbam_api.knowledge.service import read_okf_part
from sbam_api.projects.models import Project
from sbam_api.projects.repository import ProjectRepository
from sbam_api.sow.models import SowVersion
from sbam_api.sow.repository import SowVersionRepository
from sbam_api.sow.service import Generation, record_generation
from sbam_api.storage.base import StorageBackend
from sbam_api.storage.factory import make_backend
from sbam_contracts.okf import BundleManifest
from sbam_contracts.pipeline import IdResult, SowGenerateInput, StageRef
from sbam_contracts.runs import TaskQueue
from sbam_contracts.sow import SECTIONS, AnyCitation, FdeCitation, SowDocument
from sbam_contracts.sow_api import SowVerification
from sbam_contracts.sow_clarify import answers_block
from sbam_contracts.state_machines import KnowledgeVersionState, SowVersionState
from sqlalchemy.orm import Session, sessionmaker
from temporalio import activity
from temporalio.exceptions import ApplicationError

from sbam_workers import mirror
from sbam_workers.fenced import fenced_rerun
from sbam_workers.knowledge.masking import Masker, Vault, flagged_from_masters
from sbam_workers.llm.client import (
    ContextTooLarge,
    LlmClient,
    LlmRequestRejected,
    LlmTransportError,
)
from sbam_workers.llm.embed import EmbedMeter, SqlVectorCache, embed, embed_cached, metered
from sbam_workers.llm.reask import CODE_HINTS, SchemaInvalidAfterRetries
from sbam_workers.llm.registry import PromptRegistry
from sbam_workers.llm.store import LlmScope, SqlCallStore
from sbam_workers.llm.trace import LangfuseTracer
from sbam_workers.registry import activity_for
from sbam_workers.settings import WorkerSettings
from sbam_workers.sow.context import (
    Bundle,
    Embed,
    SowContext,
    build_context,
    prompt_budget,
    sow_masters,
)
from sbam_workers.sow.grounding import check_grounding
from sbam_workers.sow.mapreduce import run_map_reduce
from sbam_workers.sow.staged import run_staged

log = logging.getLogger("sbam_workers.sow.generate")

ALIAS: Final = "sbam-sow"
PROMPT_ID: Final = "sow-generate"
GENERATE_SOW_ATTEMPTS: Final = 3  # ProjectPipeline's PLAN uses the same (a test checks)
SCHEMA_INVALID: Final = "SchemaInvalidAfterRetries"
KNOWLEDGE_NOT_READY: Final = "KnowledgeNotReady"
LLM_UNAVAILABLE: Final = "LLM_UNAVAILABLE"
# Error reasons stored on a GENERATION_FAILED version (codes, never document text).
REASONS: Final = {
    SCHEMA_INVALID: "SCHEMA_INVALID",
    "ContextTooLarge": "CONTEXT_TOO_LARGE",
    "LlmRequestRejected": "LLM_REJECTED",
    LLM_UNAVAILABLE: LLM_UNAVAILABLE,
}
_SAFE_ID = re.compile(r"^[A-Za-z0-9#:._-]{1,80}$")
NO_MASTER_RULES: Final = "this project's Rules master has no rule, so rule_refs must be []"


@dataclass(frozen=True)
class SowDeps:
    sessions: sessionmaker[Session]
    storage: StorageBackend
    llm: LlmClient
    embed: Embed
    budget_tokens: int
    keyring: KeyRing  # masking Vault (ADR 0030 companion): `_bundle`'s own masters.jsonl read
    attempts: int = GENERATE_SOW_ATTEMPTS
    # #1016: with embedding relevance on, ranking reads the tenant's vector cache, so chunk text
    # embedded at ingestion is not embedded again. None: `embed` (no cache), as before.
    embed_for: Callable[[uuid.UUID, uuid.UUID], Embed] | None = None
    # #884: `single` (today's one call) | `map_reduce` (a digest per document, then one reduce call)
    # | `staged` (#1300 follow-up: one SOW call, then one call per module for its features)
    mode: str = "single"


# --- checks and SBAM's own fields -----------------------------------------------------------------


def _citations(doc: SowDocument) -> list[tuple[str, AnyCitation]]:
    """Every citation with the path the re-ask names it by."""
    out: list[tuple[str, AnyCitation]] = []
    for name in SECTIONS:
        section = getattr(doc, name)
        if not isinstance(section, list):
            out += [(f"{name}.citations", c) for c in section.citations]
    for i, m in enumerate(doc.modules):
        out += [(f"modules.{i}.citations", c) for c in m.citations]
    for i, f in enumerate(doc.features):
        out += [(f"features.{i}.citations", c) for c in f.citations]
    return out


def citation_errors(
    context: SowContext, citations: Sequence[tuple[str, AnyCitation]]
) -> tuple[str, ...]:
    """Every citation names an id that was sent, with a document version that id belongs to."""
    errors: list[str] = []
    for path, c in citations:
        if isinstance(c, FdeCitation):  # only an FDE can author one; the model never may
            errors.append(f"{path}: FDE_CITATION_NOT_ALLOWED")
            continue
        ref = c.okf_ref_id if _SAFE_ID.match(c.okf_ref_id) else "<id>"
        docs = context.citable.get(context.resolve(c.okf_ref_id))
        if docs is None:
            errors.append(f"{path}: UNKNOWN_CITATION {ref}")
        elif c.document_version_id not in docs:
            errors.append(f"{path}: CITATION_DOCUMENT_MISMATCH {ref}")
    return tuple(dict.fromkeys(errors))  # once each, in order


def check_citations(context: SowContext) -> Callable[[SowDocument], tuple[str, ...]]:
    return lambda doc: citation_errors(context, _citations(doc))


def check_rule_refs(context: SowContext) -> Callable[[SowDocument], tuple[str, ...]]:
    """Every `rule_refs` id is a Rules master id the model was shown. A rule the documents name
    themselves (R-01) is not one, and a guessed `RULE-*` is an invented rule (WG37)."""

    def check(doc: SowDocument) -> tuple[str, ...]:
        refs = doc.rules_constraints.rule_refs
        bad = [i for i, ref in enumerate(refs) if ref not in context.rule_ids]
        if not bad:
            return ()
        # the ids that exist are the tenant's master data (safe ids only), never document text
        exist = sorted(i for i in context.rule_ids if _SAFE_ID.match(i))
        known = f"Rules master ids that exist: {', '.join(exist)}" if exist else NO_MASTER_RULES
        why = CODE_HINTS["UNKNOWN_RULE_REF"]
        return tuple(
            f"rules_constraints.rule_refs[{i}]: UNKNOWN_RULE_REF ({why}; {known})" for i in bad
        )

    return check


def check_document(context: SowContext) -> Callable[[SowDocument], tuple[str, ...]]:
    """Citations, rule ids, and (#1300 follow-up) no number or role the documents do not state."""
    citations, rules = check_citations(context), check_rule_refs(context)
    grounded = check_grounding(context.blocks)
    return lambda doc: (*citations(doc), *rules(doc), *grounded(doc))


def finalize(doc: SowDocument, context: SowContext) -> dict[str, Any]:
    """SBAM's fields on the model's answer: feature ids `F-<module>-<n>` (module order, then the
    model's order) and each citation's location as the bundle has it. Validated again."""
    data = doc.model_dump(mode="json")
    counts: dict[str, int] = {}
    for feature in data["features"]:
        module = feature["module_id"].removeprefix("M-")
        counts[module] = counts.get(module, 0) + 1
        feature["id"] = f"F-{module}-{counts[module]}"

    def fix(node: Any) -> None:
        if isinstance(node, dict):
            for c in node.get("citations", []):
                if "okf_ref_id" not in c:
                    continue
                c["okf_ref_id"] = context.resolve(c["okf_ref_id"])  # the stored id is the OKF one
                where = context.locations.get(
                    (c["okf_ref_id"], uuid.UUID(c["document_version_id"]))
                )
                if where is not None:
                    c["location"] = dict(where)
            for value in node.values():
                fix(value)
        elif isinstance(node, list):
            for value in node:
                fix(value)

    fix(data)
    return SowDocument.model_validate(data).model_dump(mode="json")


# --- the step -------------------------------------------------------------------------------------


def _ctx(inp: StageRef) -> TenantContext:
    return TenantContext(inp.tenant_id, inp.project_id)


def _existing(deps: SowDeps, inp: StageRef) -> tuple[uuid.UUID, str, str | None] | None:
    with deps.sessions() as session:
        row: SowVersion | None = SowVersionRepository(session, _ctx(inp)).by_run(
            inp.run_id, inp.ref_id
        )
        return None if row is None else (row.id, row.state, row.error_reason)


def _bundle(deps: SowDeps, inp: StageRef) -> Bundle:
    with deps.sessions() as session:
        row: KnowledgeVersion | None = KnowledgeVersionRepository(session, _ctx(inp)).get(
            inp.ref_id
        )
        ready = row is not None and row.state == KnowledgeVersionState.READY.value
        if row is None or not ready or not row.okf_bundle_key or not row.okf_sha256:
            raise ApplicationError(
                "knowledge version is not READY", type=KNOWLEDGE_NOT_READY, non_retryable=True
            )
        head = read_okf_part(deps.storage, row.okf_bundle_key)
        if hashlib.sha256(head).hexdigest() != row.okf_sha256:
            raise ApplicationError(
                "bundle.json does not match okf_sha256", type="HASH_MISMATCH", non_retryable=True
            )
        loaded = load(deps.storage, row)
        project: Project | None = ProjectRepository(session, _ctx(inp)).get(inp.project_id)
        goal = project.goal if project is not None else None  # #720: as it is now
        manifest = BundleManifest.model_validate_json(head)
        masters = manifest.parts.get("masters.jsonl")
        text = read_okf_part(deps.storage, masters.storage_key).decode("utf-8") if masters else ""
        if text:
            # ADR 0030 companion: this masters.jsonl is read straight from storage, not from
            # Cognee's already-masked dataset, so it still carries whatever `cognee_adapter.add`
            # would have masked. Mask it with the same project Vault (same tokens as the build),
            # so the SOW/ISATVON prompt never sees a value the admin flagged or a detector finds.
            vault = Vault(deps.sessions, _ctx(inp), deps.keyring)
            masker = Masker(vault, flagged_from_masters(text))
            text = masker.mask_jsonl(text)
    # B: only the master data a SOW uses, so the documents get the room (ISATVON keeps it whole)
    return Bundle(
        list(loaded.chunks.values()), loaded.entities, loaded.relations, sow_masters(text), goal
    )


def _record(deps: SowDeps, inp: StageRef, gen: Generation) -> uuid.UUID:
    def business(session: Session) -> uuid.UUID:
        version = record_generation(session, _ctx(inp), gen, correlation_id=inp.correlation_id)
        session.commit()
        return version.id

    return fenced_rerun(
        deps.sessions,
        inp.tenant_id,
        inp.run_id,
        "sow_record:" + str(inp.run_id),
        [str(inp.run_id)],
        business,
    )


def _failed(deps: SowDeps, inp: StageRef, kind: str, message: str) -> ApplicationError:
    gen = Generation(inp.run_id, inp.ref_id, None, None, error_reason=REASONS[kind])
    version_id = _record(deps, inp, gen)
    log.warning(
        "SOW generation failed",
        extra={
            "project_id": str(inp.project_id),
            "sow_version_id": str(version_id),
            "type": kind,
            "cause": message[:200],  # status and upstream error type, never document text
        },
    )
    return ApplicationError(message, type=kind, non_retryable=True)


async def generate_version(
    deps: SowDeps,
    inp: StageRef,
    scope: LlmScope,
    *,
    hint: str | None = None,
    fresh: bool = False,
    answers: str | None = None,
) -> uuid.UUID:
    """The SOW version of run `inp`; see the module docstring. `fresh` (an explicit Regenerate)
    asks the model again even when the same input was answered before. `answers`: the FDE's
    replies to the pre-SOW clarification questions (sow/clarify.py), an `answers` data block.
    Every mode uses them: single puts them in the context, staged in its plan, outline and
    per-module calls, map_reduce in the reduce step. A version already stored for this run is
    returned as it is, answers or not, even with `fresh=True`: a new run (new run_id) is required
    to have new answers incorporated.
    """
    done = await asyncio.to_thread(_existing, deps, inp)
    if done is not None:
        version_id, state, reason = done
        if state == SowVersionState.GENERATION_FAILED.value:
            kind = next((k for k, v in REASONS.items() if v == reason), SCHEMA_INVALID)
            raise ApplicationError(f"already failed: {reason}", type=kind, non_retryable=True)
        return version_id

    bundle = await asyncio.to_thread(_bundle, deps, inp)
    embed = deps.embed if deps.embed_for is None else deps.embed_for(inp.tenant_id, inp.project_id)
    map_reduce = deps.mode == "map_reduce"
    staged = deps.mode == "staged"
    verification: SowVerification | None = None  # DF-30: only staged mode can leave gaps
    if not map_reduce and not staged:
        context = await build_context(bundle, embed, budget_tokens=deps.budget_tokens, hint=hint)
        if answers:  # the FDE's own facts: a data block, and a grounding source (grounding.py)
            context.blocks["answers"] = answers
    try:
        if staged:  # a plan pass, then one call per module that writes its features in full
            result, context, verification = await run_staged(
                deps.llm,
                bundle,
                embed,
                scope,
                budget_tokens=deps.budget_tokens,
                check_document=check_document,
                citation_errors=citation_errors,
                hint=hint,
                fresh=fresh,
                answers=answers,
            )
        elif map_reduce:
            result, context = await run_map_reduce(
                deps.llm,
                bundle,
                embed,
                scope,
                budget_tokens=deps.budget_tokens,
                check_document=check_document,
                hint=hint,
                fresh=fresh,
                answers=answers,
            )
        else:
            result = await deps.llm.run(
                ALIAS,
                PROMPT_ID,
                SowDocument,
                context.blocks,
                scope,
                validate=check_document(context),
                manifest_extra=context.manifest,
                fresh=fresh,
            )
    except SchemaInvalidAfterRetries as exc:
        raise await asyncio.to_thread(
            _failed, deps, inp, SCHEMA_INVALID, f"{len(exc.attempts)} answers failed the checks"
        ) from None
    except (ContextTooLarge, LlmRequestRejected) as exc:
        kind = type(exc).__name__
        raise await asyncio.to_thread(_failed, deps, inp, kind, str(exc)) from None
    except LlmTransportError:
        if scope.attempt < deps.attempts:
            raise
        raise await asyncio.to_thread(
            _failed, deps, inp, LLM_UNAVAILABLE, "Bifrost unavailable on the last attempt"
        ) from None

    structured = finalize(result.output, context)
    gen = Generation(
        inp.run_id,
        inp.ref_id,
        structured,
        result.llm_call_id,
        verification=None if verification is None else verification.model_dump(mode="json"),
    )
    version_id = await asyncio.to_thread(_record, deps, inp, gen)
    log.info(
        "SOW generated",
        extra={
            "project_id": str(inp.project_id),
            "sow_version_id": str(version_id),
            "mode": context.mode,
            "modules": len(structured["modules"]),
            "features": len(structured["features"]),
            "llm_attempts": result.attempts,
        },
    )
    return version_id


# --- the activity ---------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _deps() -> SowDeps:
    settings = WorkerSettings()  # type: ignore[call-arg]  # values from the env
    sessions = mirror.sessions()

    async def embed_texts(texts: list[str]) -> list[list[float]]:
        return await embed(settings, texts)

    def embed_for(tenant_id: uuid.UUID, project_id: uuid.UUID) -> Embed:
        cache = SqlVectorCache(sessions, tenant_id, project_id)

        async def cached(texts: list[str]) -> list[list[float]]:
            # read only: a ranking text may be a section question, not a document's text
            return await embed_cached(settings, texts, cache, store=False)

        return cached

    return SowDeps(
        sessions=sessions,
        storage=make_backend(settings),
        llm=LlmClient(settings, PromptRegistry(), SqlCallStore(sessions), LangfuseTracer(settings)),
        embed=embed_texts,
        embed_for=embed_for if settings.relevance_method == "embedding" else None,
        budget_tokens=prompt_budget(settings),
        keyring=keyring_from_settings(Settings()),  # type: ignore[call-arg]  # values from the env
        mode=settings.sow_generation_mode,
    )


def _activity_scope(inp: StageRef) -> LlmScope:
    """The LLM scope of the running activity (shared by `generate_sow` and `clarify_sow`)."""
    info = activity.info()
    return LlmScope(
        tenant_id=inp.tenant_id,
        project_id=inp.project_id,
        correlation_id=inp.correlation_id,
        temporal_workflow_id=info.workflow_id or "",
        # the run id: a second run of this workflow id restarts activity ids at 1, and the replay
        # key alone would hand it the first run's answer (#930); a retry in a run still replays
        activity_id=f"{info.workflow_run_id}:{info.activity_id}",
        attempt=info.attempt,
    )


@activity_for(TaskQueue.LLM)
@activity.defn(name="generate_sow")
async def generate_sow(inp: SowGenerateInput) -> IdResult:
    """The SOW version id. Non-retryable failure type: SchemaInvalidAfterRetries."""
    scope = _activity_scope(inp)
    ref = StageRef(**inp.model_dump(exclude={"hint", "fresh", "answers"}))
    answers = answers_block(inp.answers) if inp.answers else None
    deps = _deps()
    with metered(EmbedMeter.of(deps.llm, scope)):  # #1124: ranking embeddings are recorded
        return IdResult(
            id=await generate_version(
                deps, ref, scope, hint=inp.hint, fresh=inp.fresh, answers=answers
            )
        )
