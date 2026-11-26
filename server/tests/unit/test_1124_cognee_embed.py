"""#1124 (PR-b): Cognee's embedding engine goes through the tenant vector cache, metered. A fake
engine stands in for Cognee's `OpenAICompatibleEmbeddingEngine`; Bifrost is a fake transport."""

import asyncio
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from cognee.infrastructure.databases.vector.embeddings.EmbeddingEngine import EmbeddingResult
from llm_db import FakeBifrost, llm_sessions, rows, scope, settings
from sbam_api.llm.models import EmbeddingCacheEntry
from sbam_workers.knowledge import cognee_embed
from sbam_workers.llm import meter
from sbam_workers.llm.budget import Budget
from sbam_workers.llm.embed import EMBED_DIMS, EMBED_MODEL
from sbam_workers.llm.store import SqlCallStore
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

TENANT_A, TENANT_B, PROJECT = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def answer(n: int = 1, **usage: Any) -> dict[str, Any]:
    return {
        "model": f"openai/{EMBED_MODEL}",
        "data": [{"index": i, "embedding": [0.5] * EMBED_DIMS} for i in range(n)],
        "usage": {"prompt_tokens": 7, **usage},
    }


class FakeEngine:
    """Cognee's engine protocol; `embed_text` is what the cache replaces."""

    model = "openai/sbam-embed"

    def __init__(self, dims: int = EMBED_DIMS) -> None:
        self.dims, self.calls = dims, 0

    async def embed_text(self, text: list[str]) -> EmbeddingResult:
        self.calls += 1
        return EmbeddingResult([[9.0]] * len(text), tokens=1)

    def get_vector_size(self) -> int:
        return self.dims


@dataclass
class World:
    bifrost: FakeBifrost
    sessions: sessionmaker[Session]
    engine: FakeEngine

    def embed(self, texts: list[str], tenant: uuid.UUID = TENANT_A) -> Any:
        async def go() -> Any:
            with meter.metered(tenant, PROJECT, "cognify"):
                return await self.engine.embed_text(texts)

        return asyncio.run(go())

    def rows(self, tenant: uuid.UUID = TENANT_A) -> list[Any]:
        return rows(self.sessions, scope(tenant_id=tenant, project_id=PROJECT, **_COGNIFY))


_COGNIFY = {"temporal_workflow_id": "cognee", "activity_id": "cognify"}


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    def make(replies: list[Any] | None = None, **over: Any) -> World:
        bifrost = FakeBifrost(replies or [answer()])
        real = httpx.AsyncClient
        monkeypatch.setattr(
            httpx, "AsyncClient", lambda *a, **k: real(transport=httpx.MockTransport(bifrost))
        )
        sessions = llm_sessions()
        EmbeddingCacheEntry.__table__.create(sessions.kw["bind"])  # type: ignore[attr-defined]
        conf = settings(**over)
        store = SqlCallStore(sessions)
        cognee_embed.configure(store, Budget(conf, store), conf, sessions)
        engine = FakeEngine()
        assert cognee_embed.install_embedding_cache(engine)
        return World(bifrost, sessions, engine)

    yield make
    monkeypatch.setattr(cognee_embed, "_deps", None)


def test_1124_t01_a_cached_chunk_text_makes_no_embed_call(world: Any) -> None:
    w = world()
    first = w.embed(["chunk one"])
    second = w.embed(["chunk one"])  # a rebuild of the same document
    assert len(w.bifrost.requests) == 1 and w.engine.calls == 0
    assert list(first) == list(second) and len(first[0]) == EMBED_DIMS
    assert (first.tokens, second.tokens) == (7, 0)  # Cognee's gateway reads `tokens`


def test_1124_t02_tenant_b_never_gets_tenant_a_vector(world: Any) -> None:
    w = world()
    w.embed(["shared text"], TENANT_A)
    w.embed(["shared text"], TENANT_B)
    assert len(w.bifrost.requests) == 2  # B missed: A's vector was never served to it
    with w.sessions() as session:
        owners = session.scalars(select(EmbeddingCacheEntry.tenant_id)).all()
    assert sorted(map(str, owners)) == sorted(map(str, [TENANT_A, TENANT_B]))


def test_1124_t03_cognee_embedding_writes_llm_calls_rows(world: Any) -> None:
    w = world([answer(2, cost={"total_cost": 0.001})])
    w.embed(["a", "b"])
    [row] = w.rows()
    assert (row.alias, row.prompt_id, row.status, row.tokens_in) == (
        "sbam-embed",
        "embed",
        "SUCCEEDED",
        7,
    )
    assert row.context_manifest == {"embed": {"texts": 2, "cached": 0}}
    assert str(row.cost_usd) == "0.001000"


def test_1124_t04_budget_cap_stops_cognee_embedding(world: Any) -> None:
    w = world([answer(cost={"total_cost": 2})], llm_project_budget_usd="1")
    w.embed(["a"])  # spends $2 of $1

    async def go() -> meter.Stop:
        with meter.metered(TENANT_A, PROJECT, "cognify") as stop:
            with pytest.raises(meter.CogneeStopped) as err:
                await w.engine.embed_text(["b"])
            assert err.value.cause is meter.StopCause.TOKEN_CAP
            return stop

    stop = asyncio.run(go())
    assert stop.error is not None and stop.error.cause is meter.StopCause.TOKEN_CAP
    assert len(w.bifrost.requests) == 1  # the refused call never reached Bifrost


def test_1124_a_credit_refusal_stops_cognee_embedding_as_777_does(world: Any) -> None:
    refused = httpx.Response(502, json={"error": {"code": meter.CREDIT_MARKER}})
    w = world([refused])
    with pytest.raises(meter.CogneeStopped) as err:
        w.embed(["a"])
    assert err.value.cause is meter.StopCause.CREDIT_EXHAUSTED


def test_1124_outside_a_metered_block_falls_back_to_the_original_engine(world: Any) -> None:
    w = world()
    got = asyncio.run(w.engine.embed_text(["a"]))
    assert list(got) == [[9.0]] and w.engine.calls == 1 and w.bifrost.requests == []


def test_1124_install_is_idempotent_and_refuses_another_size(world: Any) -> None:
    w = world()
    patched = w.engine.embed_text
    assert cognee_embed.install_embedding_cache(w.engine) and w.engine.embed_text is patched
    other = FakeEngine(dims=768)
    assert not cognee_embed.install_embedding_cache(other)
    assert asyncio.run(other.embed_text(["a"])).tokens == 1  # left as Cognee's own
