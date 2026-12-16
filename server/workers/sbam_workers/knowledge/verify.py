"""Verify (#1487): the `verify_knowledge` and `record_verify_failure` activities.

`verify_version` is the whole step and takes its dependencies as arguments, so tests run it with a
fake model, a fake bundle loader and SQLite; the activity only builds the real ones. For one
knowledge version:
  * it must be readable (READY or OUTDATED with its OKF bundle), else KNOWLEDGE_NOT_READY
    (non-retryable);
  * the model (`sbam-verify`, prompt `verify-knowledge`) gets the project's goal, the most connected
    entities with their relations, and the first text passages of the bundle (both capped), and
    answers a `KnowledgeVerifyAnswer`: up to five question/answer pairs;
  * the pairs are stored on the version as a READY `KnowledgeVerification`. An answer that never
    fits the schema, a request the provider refuses, a context too large or an empty graph is stored
    as FAILED with a code; a transport error fails the activity (Temporal retries it, then the
    workflow records the failure with `record_verify_failure`).
The bundle's text is data; only the pairs are taken from the answer. Nothing here logs document
text, entity names or the goal.
"""

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, Final, Protocol

from sbam_api.db.repository import TenantContext
from sbam_api.knowledge.graph import Loaded, load
from sbam_api.knowledge.models import KnowledgeVersion
from sbam_api.knowledge.repository import KnowledgeVersionRepository
from sbam_api.projects.models import Project
from sbam_api.projects.repository import ProjectRepository
from sbam_api.storage.factory import make_backend
from sbam_contracts.knowledge import KnowledgeVerification, KnowledgeVerifyAnswer
from sbam_contracts.pipeline import StageRef
from sbam_contracts.runs import TaskQueue
from sbam_contracts.state_machines import KnowledgeVersionState
from sqlalchemy.orm import Session, sessionmaker
from temporalio import activity
from temporalio.exceptions import ApplicationError

from sbam_workers import mirror
from sbam_workers.fenced import fenced_rerun
from sbam_workers.llm.client import ContextTooLarge, LlmClient, LlmRequestRejected, LlmResult
from sbam_workers.llm.reask import SchemaInvalidAfterRetries
from sbam_workers.llm.registry import PromptRegistry
from sbam_workers.llm.store import LlmScope, SqlCallStore
from sbam_workers.llm.trace import LangfuseTracer
from sbam_workers.registry import activity_for
from sbam_workers.settings import WorkerSettings

log = logging.getLogger("sbam_workers.knowledge.verify")

ALIAS: Final = "sbam-verify"
PROMPT: Final = "verify-knowledge"
KNOWLEDGE_NOT_READY: Final = "KNOWLEDGE_NOT_READY"
EMPTY_GRAPH: Final = "EMPTY_GRAPH"
MAX_ENTITIES: Final = 60  # the most connected ones: what the graph is mostly about
MAX_RELATIONS_PER_ENTITY: Final = 6
MAX_PASSAGES_CHARS: Final = 12_000  # the first passages of the bundle, in bundle order
MAX_PASSAGE_CHARS: Final = 1_500
READABLE: Final = {KnowledgeVersionState.READY.value, KnowledgeVersionState.OUTDATED.value}


class Asker(Protocol):
    """The part of `LlmClient` this step uses (a fake in the tests)."""

    async def run(
        self,
        alias: str,
        prompt_id: str,
        output_type: type[KnowledgeVerifyAnswer],
        context: Mapping[str, str],
        scope: LlmScope,
        *,
        validate: Callable[[KnowledgeVerifyAnswer], tuple[str, ...]] | None = None,
        subject: Mapping[str, str] | None = None,
        manifest_extra: Mapping[str, Any] | None = None,
    ) -> LlmResult[KnowledgeVerifyAnswer]: ...


@dataclass(frozen=True)
class VerifyDeps:
    sessions: sessionmaker[Any]
    asker: Asker
    loader: Callable[[KnowledgeVersion], Loaded]  # the version's parsed OKF bundle
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)


def _ctx(inp: StageRef) -> TenantContext:
    return TenantContext(inp.tenant_id, inp.project_id)


def _source(deps: VerifyDeps, inp: StageRef) -> tuple[Loaded, str]:
    """The bundle and the project's goal; KNOWLEDGE_NOT_READY when the version cannot be read."""
    with deps.sessions() as session:
        row: KnowledgeVersion | None = KnowledgeVersionRepository(session, _ctx(inp)).get(
            inp.ref_id
        )
        if row is None or row.state not in READABLE or not row.okf_bundle_key:
            raise ApplicationError(
                "knowledge version is not readable", type=KNOWLEDGE_NOT_READY, non_retryable=True
            )
        loaded = deps.loader(row)
        project: Project | None = ProjectRepository(session, _ctx(inp)).get(inp.project_id)
        return loaded, (project.goal or "") if project is not None else ""


def render_entities(loaded: Loaded) -> str:
    """The most connected entities, one block each: `Type: Name` and its relations."""
    ranked = sorted(loaded.entities, key=lambda e: (-loaded.degree.get(e.id, 0), e.name, e.id))
    lines: dict[str, list[str]] = {}
    for r in sorted(loaded.relations, key=lambda r: r.id):
        source, target = loaded.by_id.get(r.from_), loaded.by_id.get(r.to)
        if source is not None and target is not None:
            lines.setdefault(r.from_, []).append(f"-[{r.type}]-> {target.name}")
            lines.setdefault(r.to, []).append(f"<-[{r.type}]- {source.name}")
    blocks = []
    for e in ranked[:MAX_ENTITIES]:
        related = lines.get(e.id, [])[:MAX_RELATIONS_PER_ENTITY]
        blocks.append("\n".join([f"{e.type}: {e.name}", *(f"  {x}" for x in related)]))
    return "\n".join(blocks)


def render_passages(loaded: Loaded) -> str:
    """The bundle's first readable passages, each capped, until the budget is used."""
    out: list[str] = []
    used = 0
    for chunk in loaded.chunks.values():
        text = chunk.text.strip()
        if not text or chunk.unreadable:
            continue
        piece = text[:MAX_PASSAGE_CHARS]
        if used + len(piece) > MAX_PASSAGES_CHARS:
            break
        out.append(piece)
        used += len(piece)
    return "\n\n---\n\n".join(out)


def _store(deps: VerifyDeps, inp: StageRef, result: KnowledgeVerification) -> None:
    def business(session: Session) -> None:
        row: KnowledgeVersion | None = KnowledgeVersionRepository(session, _ctx(inp)).get(
            inp.ref_id
        )
        if row is None:
            return  # deleted meanwhile: nothing to keep
        row.verification = result.model_dump(mode="json")
        session.commit()

    fenced_rerun(
        deps.sessions,
        inp.tenant_id,
        inp.run_id,
        f"verify_store:{inp.ref_id}:{result.model_dump_json()[:80]}",
        [f"{inp.ref_id}:{result.model_dump_json()[:80]}"],
        business,
    )


def failed(deps: VerifyDeps, error: str) -> KnowledgeVerification:
    return KnowledgeVerification(state="FAILED", error=error[:120], generated_at=deps.clock())


async def verify_version(deps: VerifyDeps, inp: StageRef, scope: LlmScope) -> KnowledgeVerification:
    """Ask for the pairs and store them (READY), or store why not (FAILED); see the module doc."""
    loaded, goal = await asyncio.to_thread(_source, deps, inp)
    entities, passages = render_entities(loaded), render_passages(loaded)
    if not entities.strip() and not passages.strip():
        result = failed(deps, EMPTY_GRAPH)
    else:
        try:
            answer = await deps.asker.run(
                ALIAS,
                PROMPT,
                KnowledgeVerifyAnswer,
                {"goal": goal, "entities": entities, "passages": passages},
                scope,
                subject={"knowledge_version_id": str(inp.ref_id)},
            )
            result = KnowledgeVerification(
                state="READY", pairs=list(answer.output.pairs), generated_at=deps.clock()
            )
        except (SchemaInvalidAfterRetries, LlmRequestRejected, ContextTooLarge) as exc:
            log.warning(
                "verify pairs not written",
                extra={"knowledge_version_id": str(inp.ref_id), "exc_type": type(exc).__name__},
            )
            result = failed(deps, type(exc).__name__)
    await asyncio.to_thread(_store, deps, inp, result)
    return result


@lru_cache(maxsize=1)
def _deps() -> VerifyDeps:
    settings = WorkerSettings()  # type: ignore[call-arg]  # values come from the environment
    sessions = mirror.sessions()
    storage = make_backend(settings)
    return VerifyDeps(
        sessions=sessions,
        asker=LlmClient(
            settings, PromptRegistry(), SqlCallStore(sessions), LangfuseTracer(settings)
        ),
        loader=lambda row: load(storage, row),
    )


@activity_for(TaskQueue.LLM)
@activity.defn(name="verify_knowledge")
async def verify_knowledge(inp: StageRef) -> str:
    """The stored state, READY or FAILED."""
    info = activity.info()
    scope = LlmScope(
        tenant_id=inp.tenant_id,
        project_id=inp.project_id,
        correlation_id=inp.correlation_id,
        temporal_workflow_id=info.workflow_id or "",
        # the run id: each Verify run asks anew; a retry inside the run replays its answer (#930)
        activity_id=f"{info.workflow_run_id}:{info.activity_id}",
        attempt=info.attempt,
    )
    return (await verify_version(_deps(), inp, scope)).state


def record_failure(deps: VerifyDeps, inp: StageRef, error: str) -> None:
    _store(deps, inp, failed(deps, error))


@activity_for(TaskQueue.LLM)
@activity.defn(name="record_verify_failure")
def record_verify_failure(inp: StageRef) -> None:
    """The run failed outside the model's answer (transport, timeouts): say so on the version."""
    record_failure(_deps(), inp, "VERIFY_FAILED")
