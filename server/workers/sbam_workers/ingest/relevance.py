"""How useful a parsed document is for the project's goal (#802): the `score_relevance` and
`parsed_documents` activities.

`score_version` is the whole step and takes its dependencies as arguments, so tests run it with a
fake model, a temp-dir storage and SQLite; the activities only build the real ones. For one document
version:
  * it must be PARSED with a CLEAN scan and have a `doc.md`, and the project must have a goal;
    otherwise nothing is asked and nothing is stored (False);
  * a version already scored against this goal (same `goal_sha256`) is not asked again (True);
  * the model (`sbam-relevance`, prompt `score-relevance`) gets the goal, the file name and the
    start of `doc.md` (at most `MAX_DOCUMENT_CHARS`), and answers a `RelevanceAnswer`. An answer
    that never fits the schema, or a request the provider refuses, leaves it unscored (False);
  * the answer is stored on the version as a `DocumentRelevance` with the goal's sha256.
It is advice only: nothing here changes the version's state, and a transport error only fails this
activity (the workflow catches it). The document text is data; only the level, score and reason are
taken from the answer. Nothing here logs document text, file names or the goal.

With `RELEVANCE_METHOD=embedding` (#1016, ADR 0046) the same activity runs `score_by_embedding`
instead, under the same skip rules: every chunk of the WHOLE `doc.md` (`okf.build_chunks`) and the
goal are embedded through the tenant's vector cache (`llm.embed.embed_cached`), and the score is the
best chunk's cosine similarity to the goal, mapped to a level by the ADR's cut-offs. The reason and
the top 3 passages (evidence) come from the document itself; no LLM is asked. A version keeps its
score only while method, embedding model and goal are unchanged. An embedding failure (no credit,
timeout) fails this activity like an LLM failure: the version stays PARSED and unscored.
"""

import asyncio
import hashlib
import logging
import math
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, Final, Protocol

import sbam_api.ingest.models  # noqa: F401 - registers DocumentVersion for the state machine
from sbam_api.db.repository import TenantContext
from sbam_api.ingest.models import Document, DocumentVersion
from sbam_api.ingest.repository import DocumentVersionRepository
from sbam_api.llm.models import SOURCE_DOCUMENT_VERSION
from sbam_api.projects.models import Project
from sbam_api.projects.repository import ProjectRepository
from sbam_api.storage.factory import make_backend
from sbam_contracts.documents import (
    RELEVANCE_REASON_MAX,
    RELEVANCE_SNIPPET_MAX,
    DocumentRelevance,
    RelevanceAnswer,
    RelevanceEvidence,
    RelevanceLevel,
    ScanStatus,
)
from sbam_contracts.okf import Location, OkfChunk
from sbam_contracts.pipeline import IdsResult, StageRef
from sbam_contracts.runs import RunInput, TaskQueue
from sbam_contracts.state_machines import DocumentVersionState as S
from sqlalchemy.orm import Session, sessionmaker
from temporalio import activity
from temporalio.common import RetryPolicy

from sbam_workers import mirror
from sbam_workers.fenced import fenced_rerun
from sbam_workers.knowledge import okf
from sbam_workers.llm.client import ContextTooLarge, LlmClient, LlmRequestRejected, LlmResult
from sbam_workers.llm.embed import (
    EMBED_MODEL,
    EmbedMeter,
    SqlVectorCache,
    embed_cached,
    metered,
)
from sbam_workers.llm.reask import SchemaInvalidAfterRetries
from sbam_workers.llm.registry import PromptRegistry
from sbam_workers.llm.store import LlmScope, SqlCallStore
from sbam_workers.llm.trace import LangfuseTracer
from sbam_workers.registry import activity_for
from sbam_workers.settings import WorkerSettings

log = logging.getLogger("sbam_workers.ingest.relevance")

ALIAS: Final = "sbam-relevance"
PROMPT: Final = "score-relevance"
MAX_DOCUMENT_CHARS: Final = 16_000  # the start of doc.md: enough to tell what a document is
# One document's scoring, from either workflow: a short call, retried once (advice only).
SCORE_TIMEOUT: Final = timedelta(minutes=2)
SCORE_RETRY: Final = RetryPolicy(maximum_attempts=2, initial_interval=timedelta(seconds=5))
# Embedding relevance (ADR 0046): calibrated for EMBED_MODEL on the PFMEA pack. A new model needs a
# new calibration (spikes/relevance-v2) before these are trusted.
HIGH_CUT: Final = 0.45  # best-chunk cosine at or above: HIGH
MEDIUM_CUT: Final = 0.40  # at or above: MEDIUM; below: LOW
HIGH_SPAN: Final = 0.20  # HIGH_CUT + HIGH_SPAN (0.65) and above scores 100
EVIDENCE_COUNT: Final = 3

# texts, the document version they belong to (None: not a document's text) -> one vector each
Embedder = Callable[[Sequence[str], uuid.UUID | None], Awaitable[list[list[float]]]]


class Scorer(Protocol):
    """The part of `LlmClient` this step uses (a fake in the tests)."""

    async def run(
        self,
        alias: str,
        prompt_id: str,
        output_type: type[RelevanceAnswer],
        context: Mapping[str, str],
        scope: LlmScope,
        *,
        validate: Callable[[RelevanceAnswer], tuple[str, ...]] | None = None,
        subject: Mapping[str, str] | None = None,
        manifest_extra: Mapping[str, Any] | None = None,
    ) -> LlmResult[RelevanceAnswer]: ...


@dataclass(frozen=True)
class RelevanceDeps:
    sessions: sessionmaker[Any]
    storage: Any
    scorer: Scorer
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    method: str = "llm"  # WorkerSettings.relevance_method (#1016)
    embedder_for: Callable[[uuid.UUID, uuid.UUID], Embedder] | None = (
        None  # by tenant, project: its vector cache
    )


@dataclass(frozen=True)
class ScoreRun:
    """Which activity run this is: the replay-cache key names it, never the attempt."""

    workflow_id: str
    activity_id: str
    run_id: str = ""


@dataclass(frozen=True)
class Target:
    """What scoring needs from a version that may be scored."""

    md_key: str
    title: str
    goal: str
    current: dict[str, Any] | None
    json_key: str | None = None  # doc.json: the blocks the embedding scorer chunks by


def goal_sha256(goal: str) -> str:
    return hashlib.sha256(goal.encode()).hexdigest()


def _ctx(inp: RunInput) -> TenantContext:
    return TenantContext(inp.tenant_id, inp.project_id)


def _target(deps: RelevanceDeps, inp: StageRef) -> Target | None:
    with deps.sessions() as session:
        version: DocumentVersion | None = DocumentVersionRepository(session, _ctx(inp)).get(
            inp.ref_id
        )
        if (
            version is None
            or version.state != S.PARSED.value
            or version.scan_status != ScanStatus.CLEAN.value
            or not version.derived_md_key
        ):
            return None
        project: Project | None = ProjectRepository(session, _ctx(inp)).get(inp.project_id)
        if project is None or not project.goal:
            return None
        document = session.get(Document, version.document_id)
        return Target(
            md_key=version.derived_md_key,
            title=document.title if document is not None else "",
            goal=project.goal,
            current=dict(version.relevance) if version.relevance else None,
            json_key=version.derived_json_key,
        )


def _scope(inp: StageRef, run: ScoreRun) -> LlmScope:
    return LlmScope(
        tenant_id=inp.tenant_id,
        project_id=inp.project_id,
        correlation_id=inp.correlation_id,
        temporal_workflow_id=f"{run.workflow_id}:{run.run_id}",
        activity_id=f"{run.activity_id}:relevance-{inp.ref_id}",
        attempt=1,  # the replay-cache key stays the same for every attempt of this run
        sources=((SOURCE_DOCUMENT_VERSION, str(inp.ref_id)),),  # derived from this version only
    )


def _text(deps: RelevanceDeps, key: str) -> str:
    raw: bytes = deps.storage.get(key)
    return raw.decode("utf-8", errors="replace")[:MAX_DOCUMENT_CHARS]


def _store(deps: RelevanceDeps, inp: StageRef, relevance: DocumentRelevance) -> None:
    def apply(session: Session) -> None:
        version: DocumentVersion | None = DocumentVersionRepository(session, _ctx(inp)).get(
            inp.ref_id
        )
        if version is None:
            return  # deleted meanwhile: nothing to keep
        # #1016: the optional method/embed_model/evidence fields are left out at their defaults,
        # so an LLM score is stored exactly as before them
        version.relevance = relevance.model_dump(mode="json", exclude_defaults=True)
        session.commit()

    # Bar 2: the score commits under the run's grant (a replay re-runs the same idempotent
    # assignment on a rolled-back read)
    fenced_rerun(
        deps.sessions, inp.tenant_id, inp.run_id, "relevance_store", [str(inp.ref_id)], apply
    )


async def score_version(deps: RelevanceDeps, inp: StageRef, run: ScoreRun) -> bool:
    """True when the version is scored against the project's current goal; see the module doc."""
    target = await asyncio.to_thread(_target, deps, inp)
    if target is None:
        return False
    sha = goal_sha256(target.goal)
    if target.current is not None and target.current.get("goal_sha256") == sha:
        return True  # already scored against this goal
    text = await asyncio.to_thread(_text, deps, target.md_key)
    if not text.strip():
        return False
    try:
        result = await deps.scorer.run(
            ALIAS,
            PROMPT,
            RelevanceAnswer,
            {"goal": target.goal, "title": target.title, "document": text},
            _scope(inp, run),
            subject={"document_version_id": str(inp.ref_id)},
        )
    except (SchemaInvalidAfterRetries, LlmRequestRejected, ContextTooLarge) as exc:
        log.warning(
            "relevance not scored",
            extra={"document_version_id": str(inp.ref_id), "exc_type": type(exc).__name__},
        )
        return False
    answer = result.output
    relevance = DocumentRelevance(**answer.model_dump(), goal_sha256=sha, scored_at=deps.clock())
    await asyncio.to_thread(_store, deps, inp, relevance)
    return True


def level_and_score(cosine: float) -> tuple[RelevanceLevel, int]:
    """ADR 0046: the level by cut-off, and a 0-100 score inside that level's band that orders
    documents as the cosine does."""
    c = min(1.0, max(0.0, cosine))
    if c >= HIGH_CUT:
        return RelevanceLevel.HIGH, 67 + math.floor(33 * min(1.0, (c - HIGH_CUT) / HIGH_SPAN))
    if c >= MEDIUM_CUT:
        step = (c - MEDIUM_CUT) / (HIGH_CUT - MEDIUM_CUT)
        return RelevanceLevel.MEDIUM, min(66, 34 + math.floor(32 * step))
    return RelevanceLevel.LOW, min(33, math.floor(33 * c / MEDIUM_CUT))


def location_text(location: Location) -> str:
    """`sheet PCP, cell D3`, `page 3`, `line 12`, or `the document`."""
    parts = [
        f"{name} {value}"
        for name, value in (
            ("sheet", location.sheet),
            ("cell", location.cell),
            ("page", location.page),
            ("line", location.line),
        )
        if value is not None
    ]
    return (", ".join(parts) or "the document")[:RELEVANCE_REASON_MAX]


def _snippet(text: str, limit: int) -> str:
    return " ".join(text.split())[:limit]


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def _embedding_current(current: dict[str, Any] | None, sha: str) -> bool:
    return (
        current is not None
        and current.get("method") == "embedding"
        and current.get("embed_model") == EMBED_MODEL
        and current.get("goal_sha256") == sha
    )


def _document(deps: RelevanceDeps, target: Target) -> tuple[str, list[dict[str, Any]]]:
    raw: bytes = deps.storage.get(target.md_key)
    blocks = okf.parse_blocks(deps.storage.get(target.json_key) if target.json_key else None)
    return raw.decode("utf-8", errors="replace"), blocks


@dataclass(frozen=True)
class Citation:
    """The passage shown as evidence: where it is, its text and ITS OWN similarity to the goal."""

    location: Location
    text: str
    similarity: float


def _ranked(similarity: Sequence[float]) -> list[int]:
    return sorted(range(len(similarity)), key=lambda i: similarity[i], reverse=True)


def evidence_chunks(vectors: Sequence[Sequence[float]], goal: Sequence[float]) -> list[int]:
    """The chunks that become evidence: the best `EVIDENCE_COUNT` by similarity to the goal."""
    return _ranked([_cosine(v, goal) for v in vectors])[:EVIDENCE_COUNT]


def judge(
    chunks: Sequence[OkfChunk],
    vectors: Sequence[Sequence[float]],
    goal: Sequence[float],
    cited: Mapping[int, Citation] | None = None,
) -> tuple[RelevanceAnswer, list[RelevanceEvidence]]:
    """The answer and evidence for chunk vectors against the goal's vector (ADR 0046).

    Level and score come from the CHUNK similarities (the scored unit, with its context). The
    evidence cites `cited[i]` for each top chunk `i`: the block INSIDE the chunk that matched best,
    with that block's own similarity, so the snippet shown is the text its number describes. Without
    `cited` a chunk is cited as itself (its first block's location, its start)."""
    similarity = [_cosine(v, goal) for v in vectors]
    ranked = _ranked(similarity)

    def cite(i: int) -> Citation:
        found = (cited or {}).get(i)
        return found or Citation(chunks[i].location, chunks[i].text, similarity[i])

    shown = [cite(i) for i in ranked[:EVIDENCE_COUNT]]
    evidence = [
        RelevanceEvidence(
            location=location_text(c.location),
            snippet=_snippet(c.text, RELEVANCE_SNIPPET_MAX),
            similarity=round(min(1.0, max(0.0, c.similarity)), 3),
        )
        for c in shown
    ]
    level, score = level_and_score(similarity[ranked[0]])
    head = f"Best match in {evidence[0].location} (similarity {evidence[0].similarity:.2f}): "
    reason = (head + evidence[0].snippet)[:RELEVANCE_REASON_MAX].strip()
    return RelevanceAnswer(level=level, score=score, reason=reason), evidence


async def cite_best_blocks(
    embed: Embedder,
    pieces: Sequence[Sequence[okf.Piece]],
    vectors: Sequence[Sequence[float]],
    top: Sequence[int],
    goal: Sequence[float],
    version_id: uuid.UUID,
) -> dict[int, Citation]:
    """For each chunk in `top`, the block that matches the goal best. A chunk of ONE block is that
    block: its own vector is reused, nothing is embedded. Only the blocks of the multi-block top
    chunks (bounded: `EVIDENCE_COUNT` chunks) are embedded, through the same vector cache as
    everything else, so a block seen before costs nothing."""
    cited: dict[int, Citation] = {}
    many = [i for i in top if len([p for p in pieces[i] if p.text.strip()]) > 1]
    texts = [p.text for i in many for p in pieces[i] if p.text.strip()]
    block_vectors = iter(await embed(texts, version_id) if texts else [])
    for i in top:
        usable = [p for p in pieces[i] if p.text.strip()]
        if len(usable) == 1:
            cited[i] = Citation(usable[0].location, usable[0].text, _cosine(vectors[i], goal))
        elif usable:
            scored = [
                Citation(p.location, p.text, _cosine(next(block_vectors), goal)) for p in usable
            ]
            cited[i] = max(scored, key=lambda c: c.similarity)  # the first wins a tie
    return cited


async def score_by_embedding(deps: RelevanceDeps, inp: StageRef) -> bool:
    """`score_version`'s embedding twin (#1016): True when the version is scored against the
    project's current goal with the current embedding model; see the module doc."""
    if deps.embedder_for is None:
        raise RuntimeError("embedding relevance needs an embedder")
    target = await asyncio.to_thread(_target, deps, inp)
    if target is None:
        return False
    sha = goal_sha256(target.goal)
    if _embedding_current(target.current, sha):
        return True  # already scored against this goal, by this method and model
    text, blocks = await asyncio.to_thread(_document, deps, target)
    built, _, built_pieces = okf.build_chunks_with_pieces(okf.Doc(inp.ref_id, text, "", blocks))
    kept = [(c, p) for c, p in zip(built, built_pieces, strict=True) if c.text.strip()]
    if not kept:
        return False
    chunks = [c for c, _ in kept]
    pieces = [p for _, p in kept]
    embed = deps.embedder_for(inp.tenant_id, inp.project_id)
    [goal] = await embed([target.goal], None)  # a goal is no document's text: never purged
    vectors = await embed([c.text for c in chunks], inp.ref_id)
    top = evidence_chunks(vectors, goal)
    cited = await cite_best_blocks(embed, pieces, vectors, top, goal, inp.ref_id)
    answer, evidence = judge(chunks, vectors, goal, cited)
    relevance = DocumentRelevance(
        **answer.model_dump(),
        goal_sha256=sha,
        scored_at=deps.clock(),
        method="embedding",
        embed_model=EMBED_MODEL,
        evidence=evidence,
    )
    await asyncio.to_thread(_store, deps, inp, relevance)
    return True


def parsed_ids(deps: RelevanceDeps, inp: RunInput) -> list[uuid.UUID]:
    """The project's active versions that are PARSED with a CLEAN scan, oldest first."""
    with deps.sessions() as session:
        repo = DocumentVersionRepository(session, _ctx(inp))
        active: Sequence[uuid.UUID] = repo.active_ids()
        ready = repo.parsed_clean_ids(active)
        return [i for i in active if i in ready]


@lru_cache(maxsize=1)
def _deps() -> RelevanceDeps:
    settings = WorkerSettings()  # type: ignore[call-arg]  # values come from the environment
    sessions = mirror.sessions()
    scorer = LlmClient(settings, PromptRegistry(), SqlCallStore(sessions), LangfuseTracer(settings))

    def embedder_for(tenant_id: uuid.UUID, project_id: uuid.UUID) -> Embedder:
        cache = SqlVectorCache(sessions, tenant_id, project_id)

        async def embed(texts: Sequence[str], version_id: uuid.UUID | None) -> list[list[float]]:
            return await embed_cached(settings, texts, cache, document_version_id=version_id)

        return embed

    return RelevanceDeps(
        sessions=sessions,
        storage=make_backend(settings),
        scorer=scorer,
        method=settings.relevance_method,
        embedder_for=embedder_for,
    )


@activity_for(TaskQueue.INGEST)
@activity.defn(name="score_relevance")
async def score_relevance(inp: StageRef) -> IdsResult:
    info = activity.info()
    run = ScoreRun(info.workflow_id or "", info.activity_id, info.workflow_run_id or "")
    deps = _deps()
    if deps.method == "embedding":  # #1016; the workflow (and its history) is the same either way
        llm = deps.scorer
        meter = EmbedMeter.of(llm, _scope(inp, run)) if isinstance(llm, LlmClient) else None
        with metered(meter):  # #1124: embedding calls are budgeted and recorded
            scored = await score_by_embedding(deps, inp)
    else:
        scored = await score_version(deps, inp, run)
    return IdsResult(ids=[inp.ref_id] if scored else [])


@activity_for(TaskQueue.INGEST)
@activity.defn(name="parsed_documents")
def parsed_documents(inp: RunInput) -> IdsResult:
    return IdsResult(ids=parsed_ids(_deps(), inp))
