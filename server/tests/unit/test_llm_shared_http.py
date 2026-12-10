"""Audit P1-6: the production LlmClient reuses one httpx client and closes it at shutdown."""

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sbam_workers.llm import http as shared
from sbam_workers.llm.client import LlmClient
from sbam_workers.settings import WorkerSettings


def test_one_client_is_reused_within_a_loop() -> None:
    async def go() -> None:
        first = shared.shared_client()
        assert shared.shared_client() is first
        assert first.timeout.connect == shared.TIMEOUT.connect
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


def test_cookies_never_outlive_a_response() -> None:
    async def go() -> None:
        client = shared.shared_client()
        client._transport = httpx.MockTransport(  # reply with a cookie, like any server might
            lambda request: httpx.Response(200, headers={"set-cookie": "sid=tenant-a"})
        )
        await client.get("http://bifrost/x")
        assert not client.cookies
        await shared.close_shared_client()

    asyncio.run(go())


def make_client(**kw: Any) -> LlmClient:
    client = LlmClient.__new__(LlmClient)
    client.settings = SimpleNamespace(llm_timeout_seconds=5.0)  # type: ignore[assignment]
    client.http = kw.get("http")
    return client


def test_llm_client_uses_the_shared_client_when_none_is_injected() -> None:
    async def go() -> None:
        assert make_client()._http() is shared.shared_client()
        await shared.close_shared_client()

    asyncio.run(go())


def test_an_injected_client_still_wins() -> None:
    injected = httpx.AsyncClient()

    async def go() -> None:
        assert make_client(http=injected)._http() is injected

    asyncio.run(go())
    asyncio.run(injected.aclose())


def test_calls_through_the_shared_client_keep_one_connection_pool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: list[int] = []
    real = httpx.AsyncClient

    def counting(*a: Any, **k: Any) -> httpx.AsyncClient:
        built.append(1)
        return real(*a, transport=httpx.MockTransport(lambda r: httpx.Response(200)), **k)

    monkeypatch.setattr(httpx, "AsyncClient", counting)

    async def go() -> None:
        llm = make_client()
        for _ in range(5):
            await llm._http().post("http://bifrost/v1/chat/completions", json={})
        await shared.close_shared_client()

    asyncio.run(go())
    assert built == [1]


def _mock_every_new_client(monkeypatch: pytest.MonkeyPatch, handler: Any) -> list[int]:
    built: list[int] = []
    real = httpx.AsyncClient

    def counting(*a: Any, **k: Any) -> httpx.AsyncClient:
        built.append(1)
        return real(*a, transport=httpx.MockTransport(handler), **k)

    monkeypatch.setattr(httpx, "AsyncClient", counting)
    return built


def test_embed_without_an_injected_client_shares_one_pool_across_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Audit P1-6 round two: every `embed()` used to build (and close) its own client."""
    from sbam_workers.llm import embed as embed_module

    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        texts = json.loads(request.content)["input"]
        data = [{"index": i, "embedding": [1.0]} for i, _ in enumerate(texts)]
        return httpx.Response(200, json={"data": data}, headers={"set-cookie": "sid=tenant-a"})

    built = _mock_every_new_client(monkeypatch, answer)
    settings = WorkerSettings.model_construct(
        bifrost_url="http://bifrost:8080", llm_timeout_seconds=7
    )

    async def go() -> None:
        for _ in range(3):
            assert await embed_module.embed(settings, ["a", "b"]) == [[1.0], [1.0]]
        await shared.close_shared_client()

    asyncio.run(go())
    assert built == [1]  # one client for three embed() calls
    assert all("cookie" not in r.headers for r in seen)  # nothing leaks from call to call
    assert all(r.extensions["timeout"]["read"] == 7 for r in seen)  # the per-request timeout wins


def test_embed_does_not_close_an_injected_client() -> None:
    from sbam_workers.llm import embed as embed_module

    injected = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"data": [{"index": 0, "embedding": [1.0]}]})
        )
    )
    settings = WorkerSettings.model_construct(
        bifrost_url="http://bifrost:8080", llm_timeout_seconds=5
    )

    async def go() -> None:
        await embed_module.embed(settings, ["a"], http=injected)
        assert not injected.is_closed
        await injected.aclose()

    asyncio.run(go())


def test_langfuse_export_shares_the_client_and_sends_its_own_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime

    from sbam_workers.llm.trace import Generation, LangfuseTracer

    seen: list[httpx.Request] = []

    def accept(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={}, headers={"set-cookie": "sid=lf"})

    built = _mock_every_new_client(monkeypatch, accept)
    settings = WorkerSettings.model_construct(
        langfuse_host="http://langfuse-web:3000",
        langfuse_public_key="pk",
        langfuse_secret_key=SecretStr("sk"),
        langfuse_log_content=False,
    )
    now = datetime.now(UTC)
    g = Generation("t", "sbam-sow", "m", "p", "1", "tn", "pj", 1, "SUCCEEDED", now, now)

    async def go() -> None:
        tracer = LangfuseTracer(settings)
        await tracer.record(g)
        await tracer.record(g)
        assert tracer.failures == 0
        await shared.close_shared_client()

    asyncio.run(go())
    assert built == [1] and len(seen) == 2
    assert all(r.headers["authorization"].startswith("Basic ") for r in seen)
    assert all("cookie" not in r.headers for r in seen)
