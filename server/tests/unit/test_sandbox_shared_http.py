"""The sandbox egress collector's shared `httpx.AsyncClient` is built once and reused, mirroring
`llm/http.py`'s shared client (test_llm_shared_http.py), not a fresh socket per certifying run."""

import asyncio
from typing import Any

import httpx
import pytest
from sbam_workers.sandbox import http as shared
from sbam_workers.sandbox.egress import HttpEgressReader


def test_one_client_is_reused_within_a_loop() -> None:
    async def go() -> None:
        first = shared.shared_client()
        assert shared.shared_client() is first
        await shared.close_shared_client()

    asyncio.run(go())


def test_close_closes_it_and_the_next_call_builds_a_new_one() -> None:
    async def go() -> None:
        first = shared.shared_client()
        await shared.close_shared_client()
        assert first.is_closed
        second = shared.shared_client()
        assert second is not first and not second.is_closed
        await shared.close_shared_client()
        await shared.close_shared_client()  # closing twice is fine

    asyncio.run(go())


def test_a_closed_loops_client_is_dropped_not_reused() -> None:
    clients: list[httpx.AsyncClient] = []

    async def grab() -> None:
        clients.append(shared.shared_client())

    asyncio.run(grab())
    asyncio.run(grab())
    assert clients[0] is not clients[1]
    assert len(shared._clients) <= 1  # the first loop's entry was pruned
    shared._clients.clear()


def test_an_injected_client_still_wins_over_the_shared_one() -> None:
    injected = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b""))
    )
    reader = HttpEgressReader("http://collector:29000", "tok", client=injected)

    async def go() -> None:
        await reader("abc123")
        assert not injected.is_closed

    asyncio.run(go())
    asyncio.run(injected.aclose())


def test_reader_without_an_injected_client_reuses_one_pool_across_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Before this fix, every call built and tore down its own `httpx.AsyncClient`."""
    built: list[int] = []
    real = httpx.AsyncClient

    def counting(*a: Any, **k: Any) -> httpx.AsyncClient:
        built.append(1)
        return real(*a, transport=httpx.MockTransport(lambda r: httpx.Response(200)), **k)

    monkeypatch.setattr(httpx, "AsyncClient", counting)
    reader = HttpEgressReader("http://collector:29000", "tok")

    async def go() -> None:
        for _ in range(3):
            await reader("abc123")
        await shared.close_shared_client()

    asyncio.run(go())
    assert built == [1]  # one client for three calls, not three
