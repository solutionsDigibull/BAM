"""#1124 (PR-a): every `sbam-embed` call through `llm/embed.py` is budget-checked first and writes
one `llm_calls` row (tokens, cost), so the budgets count embedding spend. A cache hit makes no
call."""

import asyncio
import uuid
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

import httpx
import pytest
from llm_db import FakeBifrost, make_client, rows, scope, settings
from sbam_workers.llm.budget import BudgetExceeded
from sbam_workers.llm.client import LlmTransportError
from sbam_workers.llm.embed import (
    BATCH,
    EmbedMeter,
    embed,
    embed_cached,
    metered,
    text_sha256,
)


def answer(n: int, tokens: int, **usage: Any) -> dict[str, Any]:
    return {
        "model": "openai/text-embedding-3-small",
        "data": [{"index": i, "embedding": [0.1, 0.2]} for i in range(n)],
        "usage": {"prompt_tokens": tokens, **usage},
    }


class DictCache:
    def __init__(self, found: dict[str, list[float]]) -> None:
        self.found = found

    def get(self, shas: Sequence[str]) -> dict[str, list[float]]:
        return {sha: self.found[sha] for sha in shas if sha in self.found}

    def put(self, rows: Sequence[tuple[str, list[float]]], document_version_id: Any) -> None:
        self.found.update(rows)


def test_1124_t03_an_embedding_call_writes_one_llm_calls_row_with_tokens_and_cost() -> None:
    prices = {"sbam-embed": {"in": 2, "out": 0}}  # 500,000 tokens * $2 / M = $1
    bifrost = FakeBifrost([answer(BATCH, 1000, cost={"total_cost": 0.25}), answer(1, 500_000)])
    client, sessions = make_client(bifrost, llm_price_usd_per_mtok=prices)
    sc = scope()

    async def go() -> list[list[float]]:
        with metered(EmbedMeter.of(client, sc)):  # how the activities meter it
            return await embed(settings(), ["chunk"] * (BATCH + 1), bifrost.client)

    assert len(asyncio.run(go())) == BATCH + 1
    found = sorted(rows(sessions, sc), key=lambda r: r.tokens_in)
    assert [(r.alias, r.prompt_id, r.status, r.tokens_in, r.tokens_out) for r in found] == [
        ("sbam-embed", "embed", "SUCCEEDED", 1000, 0),
        ("sbam-embed", "embed", "SUCCEEDED", 500_000, 0),
    ]
    assert [r.cost_usd for r in found] == [Decimal("0.25"), Decimal("1")]  # reported, then priced
    assert found[0].model == "openai/text-embedding-3-small"
    assert found[0].context_manifest == {"embed": {"texts": BATCH, "cached": 0}}  # counts only


def test_1124_t03_without_a_meter_nothing_is_recorded() -> None:
    bifrost = FakeBifrost([answer(1, 10)])
    _, sessions = make_client(bifrost)
    asyncio.run(embed(settings(), ["chunk"], bifrost.client))
    assert rows(sessions, scope()) == [] and len(bifrost.requests) == 1


def test_1124_t03_cache_hits_make_no_row() -> None:
    bifrost = FakeBifrost([answer(1, 10)])
    client, sessions = make_client(bifrost)
    sc = scope()
    cache = DictCache({text_sha256(t): [1.0] for t in ("a", "b")})
    meter = EmbedMeter.of(client, sc)

    got = asyncio.run(embed_cached(settings(), ["a", "b"], cache, meter=meter, http=bifrost.client))

    assert got == [[1.0], [1.0]] and bifrost.requests == [] and rows(sessions, sc) == []
    asyncio.run(embed_cached(settings(), ["a", "c"], cache, meter=meter, http=bifrost.client))
    [row] = rows(sessions, sc)  # one miss: one call, one row, the hit counted
    assert row.context_manifest == {"embed": {"texts": 1, "cached": 1}}


def test_1124_t04_a_budget_at_its_cap_refuses_the_next_embedding_call() -> None:
    bifrost = FakeBifrost([answer(1, 10, cost={"total_cost": 2})])
    client, _ = make_client(bifrost, llm_project_budget_usd="1")
    meter = EmbedMeter.of(client, scope())
    asyncio.run(embed(settings(), ["a"], bifrost.client, meter=meter))  # spends $2 of $1
    with pytest.raises(BudgetExceeded, match="project has spent"):
        asyncio.run(embed(settings(), ["b"], bifrost.client, meter=meter))
    assert len(bifrost.requests) == 1  # the refused call never reached Bifrost


def test_1124_t03_failed_call_writes_a_failed_row() -> None:
    bifrost = FakeBifrost([httpx.Response(503)])
    client, sessions = make_client(bifrost)
    sc = scope(project_id=uuid.uuid4())
    with pytest.raises(LlmTransportError):
        asyncio.run(embed(settings(), ["a"], bifrost.client, meter=EmbedMeter.of(client, sc)))
    [row] = rows(sessions, sc)
    assert (row.status, row.tokens_in, row.cost_usd) == ("FAILED", 0, Decimal(0))
    assert row.error is not None and "503" in row.error
