"""#1016 (B3): relevance by embedding similarity, the tenant's vector cache, the purge (ADR 0046).

All model calls are faked (an httpx MockTransport standing in for Bifrost): zero real calls. The
fake embeds a text as a fixed direction: PFMEA text along one axis, anything else along another,
so the cosine to a PFMEA goal is 1 or 0 and the expected level is exact.
"""

import asyncio
import json
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest
from knowledge_db import DERIVED, TENANT, World, add_document, add_project
from sbam_api.db.repository import TenantContext
from sbam_api.ingest import retention
from sbam_api.ingest.models import DocumentVersion
from sbam_api.llm.models import EmbeddingCacheEntry
from sbam_api.llm.repository import EmbeddingCacheRepository
from sbam_api.projects.models import Project
from sbam_contracts.documents import (
    RELEVANCE_BANDS,
    RELEVANCE_REASON_MAX,
    RELEVANCE_SNIPPET_MAX,
    DocumentRelevance,
    RelevanceLevel,
)
from sbam_contracts.pipeline import StageRef
from sbam_workers.ingest.relevance import (
    HIGH_CUT,
    MAX_DOCUMENT_CHARS,
    MEDIUM_CUT,
    Embedder,
    RelevanceDeps,
    goal_sha256,
    level_and_score,
    score_by_embedding,
)
from sbam_workers.knowledge.derivatives import DOC_JSON, DOC_MD
from sbam_workers.llm.client import LlmTransportError
from sbam_workers.llm.embed import (
    EMBED_DIMS,
    EMBED_MODEL,
    SqlVectorCache,
    embed_cached,
    text_sha256,
)
from sbam_workers.settings import WorkerSettings
from sqlalchemy import func, select

GOAL = "Build an AI agent that generates a PFMEA from the process flow diagram"
SETTINGS = cast(
    WorkerSettings, SimpleNamespace(bifrost_url="http://bifrost:8080", llm_timeout_seconds=5.0)
)


class FakeBifrost:
    """Counts requests and inputs; answers `status` and `model` as told."""

    def __init__(self, model: str = EMBED_MODEL, status: int = 200) -> None:
        self.model = model
        self.status = status
        self.requests: list[list[str]] = []

    @staticmethod
    def vector(text: str) -> list[float]:
        v = [0.0] * EMBED_DIMS
        v[0 if "PFMEA" in text else 1] = 1.0
        return v

    def handle(self, request: httpx.Request) -> httpx.Response:
        inputs = json.loads(request.content)["input"]
        self.requests.append(inputs)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "payment required"})
        data = [{"index": i, "embedding": self.vector(t)} for i, t in enumerate(inputs)]
        return httpx.Response(200, json={"model": self.model, "data": data})

    @property
    def texts(self) -> int:
        return sum(len(r) for r in self.requests)


def embedder_for(w: World, fake: FakeBifrost) -> Callable[[uuid.UUID, uuid.UUID], Embedder]:
    def make(tenant_id: uuid.UUID, project_id: uuid.UUID) -> Embedder:
        cache = SqlVectorCache(w.sessions, tenant_id, project_id)

        async def embed(texts: Sequence[str], version_id: uuid.UUID | None) -> list[list[float]]:
            async with httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)) as http:
                return await embed_cached(
                    SETTINGS, texts, cache, document_version_id=version_id, http=http
                )

        return embed

    return make


@pytest.fixture
def w(tmp_path: Path) -> World:
    world = World(tmp_path)
    bind = world.sessions.kw["bind"]
    EmbeddingCacheEntry.__table__.create(bind)  # type: ignore[attr-defined]
    return world


def deps(w: World, fake: FakeBifrost) -> RelevanceDeps:
    class NoLlm:
        async def run(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("embedding mode never asks the LLM")

    return RelevanceDeps(
        sessions=w.sessions,
        storage=w.storage,
        scorer=NoLlm(),
        method="embedding",
        embedder_for=embedder_for(w, fake),
    )


def lines(*texts: str) -> tuple[str, list[dict[str, Any]]]:
    """doc.md and its doc.json blocks: one paragraph block per text, on its own line."""
    blocks = [{"type": "paragraph", "text": t, "line": i + 1} for i, t in enumerate(texts)]
    return "\n".join(texts), blocks


def parsed(
    w: World,
    text: str,
    blocks: list[dict[str, Any]] | None = None,
    project: uuid.UUID | None = None,
    tenant: uuid.UUID = TENANT,
) -> uuid.UUID:
    """A PARSED, CLEAN version with doc.md (and doc.json) linked as the parser leaves them."""
    version_id = add_document(
        w.sessions, w.storage, project or w.project, text, blocks=blocks, tenant=tenant
    )
    with w.sessions() as s:
        version = s.get(DocumentVersion, version_id)
        assert version is not None
        found = DERIVED[version_id]
        version.derived_md_key = found[DOC_MD].storage_key
        version.derived_json_key = found[DOC_JSON].storage_key if DOC_JSON in found else None
        s.commit()
    return version_id


def set_goal(w: World, goal: str, project: uuid.UUID | None = None) -> None:
    with w.sessions() as s:
        row = s.get(Project, project or w.project)
        assert row is not None
        row.goal = goal
        s.commit()


def ref(w: World, version_id: uuid.UUID, project: uuid.UUID | None = None) -> StageRef:
    base = w.run_input().model_dump()
    if project is not None:
        base["project_id"] = project
    return StageRef(**base, ref_id=version_id)


def score(w: World, fake: FakeBifrost, version_id: uuid.UUID, **kw: Any) -> bool:
    return asyncio.run(score_by_embedding(deps(w, fake), ref(w, version_id, **kw)))


def stored(w: World, version_id: uuid.UUID) -> DocumentRelevance | None:
    with w.sessions() as s:
        version = s.get(DocumentVersion, version_id)
        assert version is not None
        return DocumentRelevance.model_validate(version.relevance) if version.relevance else None


def cache_rows(w: World, tenant: uuid.UUID = TENANT) -> int:
    with w.sessions() as s:
        query = select(func.count()).where(EmbeddingCacheEntry.tenant_id == tenant)
        return int(s.scalar(query.select_from(EmbeddingCacheEntry)) or 0)


def test_1016_t01_relevant_text_only_after_16k_scores_high(w: World) -> None:
    filler = [f"Sales lead {i}: demo requested, owner pending review" for i in range(500)]
    text, blocks = lines(*filler, "PFMEA row: crimp height failure mode, severity 7")
    assert text.index("PFMEA") > MAX_DOCUMENT_CHARS  # the LLM path never sees it
    set_goal(w, GOAL)
    version_id = parsed(w, text, blocks)
    assert score(w, FakeBifrost(), version_id) is True
    rel = stored(w, version_id)
    assert rel is not None and rel.level is RelevanceLevel.HIGH and rel.score == 100
    assert (rel.method, rel.embed_model) == ("embedding", EMBED_MODEL)
    assert rel.goal_sha256 == goal_sha256(GOAL)
    # CHUNK-START location, not the exact match location: prose blocks are grouped into chunks of
    # up to TEXT_CHUNK_CHARS (okf._groups, 3b02dd74) and a chunk's location is its FIRST block's.
    # The matching row is line 501; its chunk starts at line 489. Coarser than before, accepted
    # (reviewer decision 2026-12-15, see docs/security/integration-status.md; do not treat
    # the shown snippet as proof of what matched, see the next comment).
    assert rel.evidence[0].location == "line 489" and rel.evidence[0].similarity == 1.0
    assert len(rel.evidence) == 3 and all(
        len(e.snippet) <= RELEVANCE_SNIPPET_MAX for e in rel.evidence
    )
    # The snippet is cut from the START of the chunk, so it now shows the filler before the match
    # ("Sales lead 488 ...") rather than the PFMEA row itself: a fidelity loss as well as a coarser
    # location. Pinned as-is so the change is visible; revisit with the ingest/relevance.py design
    # pass named in docs/security/integration-status.md.
    assert rel.reason.startswith("Best match in line 489 (similarity 1.00): Sales lead 488")
    assert len(rel.reason) <= RELEVANCE_REASON_MAX and GOAL not in rel.reason


def test_1016_t01_an_unrelated_document_scores_low(w: World) -> None:
    text, blocks = lines("Price list", "Lead owner: east region")
    set_goal(w, GOAL)
    version_id = parsed(w, text, blocks)
    assert score(w, FakeBifrost(), version_id) is True
    rel = stored(w, version_id)
    assert rel is not None and (rel.level, rel.score) == (RelevanceLevel.LOW, 0)


def test_1016_t02_a_goal_change_makes_one_embed_call(w: World) -> None:
    set_goal(w, GOAL)
    docs = [parsed(w, *lines("PFMEA sheet", f"control plan {i}")) for i in range(3)]
    fake = FakeBifrost()
    assert all(score(w, fake, d) for d in docs)
    before = len(fake.requests)
    assert all(score(w, fake, d) for d in docs) and len(fake.requests) == before  # same goal
    new_goal = "Build an AI agent that drafts PFMEA actions for quality engineers"
    set_goal(w, new_goal)
    fake.requests.clear()
    assert all(score(w, fake, d) for d in docs)
    assert fake.requests == [[new_goal]]  # one call, the goal; every chunk came from the cache
    assert all(stored(w, d).goal_sha256 == goal_sha256(new_goal) for d in docs)  # type: ignore[union-attr]


def test_1016_t03_the_same_text_is_embedded_once(w: World) -> None:
    set_goal(w, GOAL)
    text, blocks = lines("PFMEA sheet", "process step 10")
    first, second = parsed(w, text, blocks), parsed(w, text, blocks)
    fake = FakeBifrost()
    assert score(w, fake, first)
    calls = len(fake.requests)
    assert score(w, fake, second) and len(fake.requests) == calls  # all hits: no call
    assert stored(w, second) == stored(w, first).model_copy(  # type: ignore[union-attr]
        update={"scored_at": stored(w, second).scored_at}  # type: ignore[union-attr]
    )


def test_1016_t04_no_credit_leaves_the_document_parsed_and_unscored(w: World) -> None:
    set_goal(w, GOAL)
    version_id = parsed(w, *lines("PFMEA sheet"))
    with pytest.raises(LlmTransportError):  # the activity fails; the workflow goes on (#802)
        score(w, FakeBifrost(status=402), version_id)
    assert stored(w, version_id) is None
    with w.sessions() as s:
        assert s.get(DocumentVersion, version_id).state == "PARSED"  # type: ignore[union-attr]
    assert score(w, FakeBifrost(), version_id) and stored(w, version_id) is not None  # retry


def test_1016_t05_tenants_never_share_a_cached_vector(w: World) -> None:
    other = uuid.uuid4()
    fake = FakeBifrost()

    async def run(tenant: uuid.UUID) -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)) as http:
            await embed_cached(
                SETTINGS, ["PFMEA sheet"], SqlVectorCache(w.sessions, tenant, w.project), http=http
            )

    asyncio.run(run(TENANT))
    asyncio.run(run(other))
    assert len(fake.requests) == 2  # the second tenant did not hit the first one's row
    assert cache_rows(w, TENANT) == 1 and cache_rows(w, other) == 1
    assert (
        SqlVectorCache(w.sessions, uuid.uuid4(), w.project).get([text_sha256("PFMEA sheet")]) == {}
    )


def test_1016_t06_the_purge_removes_the_versions_vectors(w: World) -> None:
    set_goal(w, GOAL)
    gone = parsed(w, *lines("PFMEA sheet", "step 10"))
    kept = parsed(w, *lines("control plan", "step 20"))
    fake = FakeBifrost()
    assert score(w, fake, gone) and score(w, fake, kept)
    with w.sessions() as s:
        version = s.get(DocumentVersion, gone)
        assert version is not None
        version.state = "DELETED"
        document_id = version.document_id
        s.commit()
    with w.sessions() as s:
        retention.DerivedFiles().remove_references(s, TenantContext(TENANT, w.project), document_id)
        s.commit()
    with w.sessions() as s:
        owners = set(s.scalars(select(EmbeddingCacheEntry.document_version_id)))
    assert gone not in owners and kept in owners and None in owners  # the goal's row stays


def test_1016_t07_the_workflow_is_unchanged() -> None:
    """The method is chosen inside the `score_relevance` activity, so `DocumentIngestion` and
    `RelevanceRescore` schedule the same activities as before: no new `workflow.patched` marker,
    and the recorded histories in tests/temporal replay unchanged."""
    source = Path(__file__).parents[2] / "workers/sbam_workers/ingest/document_ingestion.py"
    assert "1016" not in source.read_text(encoding="utf-8")


def test_1016_t08_another_model_is_a_miss_and_never_stored(w: World) -> None:
    set_goal(w, GOAL)
    version_id = parsed(w, *lines("PFMEA sheet"))
    with w.sessions() as s:  # a vector of another model for the same text
        repo = EmbeddingCacheRepository(s, TenantContext(TENANT, w.project))
        repo.put_many([(text_sha256("PFMEA sheet"), b"\x00" * 16)], "other-model", 4, None)
        s.commit()
    other = FakeBifrost(model="other-embedder")
    assert score(w, other, version_id)
    assert other.texts == 2  # goal and chunk: the other model's row was not served
    assert cache_rows(w) == 1  # what "other-embedder" answered was used, not stored
    pinned = FakeBifrost()
    with w.sessions() as s:
        version = s.get(DocumentVersion, version_id)
        assert version is not None
        version.relevance = None
        s.commit()
    assert score(w, pinned, version_id) and pinned.texts == 2 and cache_rows(w) == 3
    assert score(w, pinned, version_id) and pinned.texts == 2  # now current: nothing asked


def test_1016_t09_llm_stays_the_default() -> None:
    assert WorkerSettings.model_fields["relevance_method"].default == "llm"
    assert RelevanceDeps.__dataclass_fields__["method"].default == "llm"


def test_1016_an_llm_score_is_rescored_in_embedding_mode(w: World) -> None:
    set_goal(w, GOAL)
    version_id = parsed(w, *lines("PFMEA sheet"))
    with w.sessions() as s:
        version = s.get(DocumentVersion, version_id)
        assert version is not None
        version.relevance = {
            "level": "LOW",
            "score": 10,
            "reason": "x",
            "goal_sha256": goal_sha256(GOAL),
            "scored_at": "2026-11-20T10:00:00Z",
        }
        s.commit()
    assert score(w, FakeBifrost(), version_id)
    assert stored(w, version_id).method == "embedding"  # type: ignore[union-attr]


def test_1016_read_only_cache_serves_hits_and_stores_nothing(w: World) -> None:
    """SOW ranking's path (`store=False`): a section question is no document's text."""
    fake = FakeBifrost()
    cache = SqlVectorCache(w.sessions, TENANT, w.project)

    async def run(texts: list[str], store: bool) -> list[list[float]]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake.handle)) as http:
            return await embed_cached(SETTINGS, texts, cache, store=store, http=http)

    asyncio.run(run(["PFMEA chunk"], True))
    asyncio.run(run(["PFMEA chunk", "What is in scope?"], False))
    assert fake.requests == [["PFMEA chunk"], ["What is in scope?"]] and cache_rows(w) == 1


@pytest.mark.parametrize(
    ("cosine", "level"),
    [
        (-0.2, RelevanceLevel.LOW),
        (0.0, RelevanceLevel.LOW),
        (MEDIUM_CUT - 1e-9, RelevanceLevel.LOW),
        (MEDIUM_CUT, RelevanceLevel.MEDIUM),
        (HIGH_CUT - 1e-9, RelevanceLevel.MEDIUM),
        (HIGH_CUT, RelevanceLevel.HIGH),
        (0.65, RelevanceLevel.HIGH),
        (1.0, RelevanceLevel.HIGH),
    ],
)
def test_1016_level_and_score_stay_in_their_band(cosine: float, level: RelevanceLevel) -> None:
    got, score_ = level_and_score(cosine)
    low, high = RELEVANCE_BANDS[got]
    assert got is level and low <= score_ <= high


def test_1016_the_score_orders_documents_as_the_cosine_does() -> None:
    scores = [level_and_score(c / 1000)[1] for c in range(0, 1001)]
    assert scores == sorted(scores) and scores[0] == 0 and scores[-1] == 100


def test_1016_a_second_project_of_the_tenant_never_reuses_the_vectors(w: World) -> None:
    """C4b: a vector is scoped to the project that produced it. Identical text in another project of the same tenant is
    embedded again and stored under that project, so one project's derived data is never served under another's authority.
    """
    second = add_project(w.sessions)
    set_goal(w, GOAL)
    set_goal(w, GOAL, second)
    text, blocks = lines("PFMEA sheet", "process step 10")
    fake = FakeBifrost()
    assert score(w, fake, parsed(w, text, blocks))
    calls = len(fake.requests)
    assert score(w, fake, parsed(w, text, blocks, project=second), project=second)
    assert len(fake.requests) > calls  # the second project asked again
    with w.sessions() as s:
        projects = set(s.scalars(select(EmbeddingCacheEntry.project_id)))
    assert projects == {w.project, second}
