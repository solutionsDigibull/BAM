# ruff: noqa: F811 - the fixtures `h` and `client` are imported from the Commit tests
"""Audit P1-4 / P1-7 on the staging routes: they answer while their database reads run (loop lag),
and the proxy reuses one HTTP client per app instead of building one per request. A shared client
keeps cookies by default; here it must carry none from one FDE's request to the next."""

import asyncio
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from loop_lag import BUDGET_SECONDS, STALL_SECONDS, Stall, async_client, live, served_during
from sbam_api.core.lifecycle import close_app_resources
from sbam_api.staging import http as staging_http
from sbam_api.staging import service as staging_service
from sbam_contracts.api import API_BASE
from test_wg17_staging_api import FakeDeployer, attach, commit, run_commit, staging_url
from test_wg18_commit_api import FakeClient, client, h  # noqa: F401 - fixtures


def running(h: Any) -> None:
    deployer = FakeDeployer()
    run_commit(h, commit(h, deployer), deployer)


def _auth(h: Any) -> dict[str, str]:
    return {"authorization": f"Bearer {h.fde()}"}


def test_p1_4_staging_reads_do_not_block_the_loop_and_the_proxy_reuses_one_client(
    h: Any, client: FakeClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    running(h)
    received: list[httpx.Request] = []

    def container(request: httpx.Request) -> httpx.Response:
        received.append(request)
        return httpx.Response(406, headers={"set-cookie": "sid=secret; Path=/"}, json={})

    attach(h, container)
    built: list[Any] = []
    real_build = staging_http._build

    def counting_build(transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
        built.append(transport)
        return real_build(transport)

    monkeypatch.setattr(staging_http, "_build", counting_build)
    stalls = {
        name: Stall(getattr(staging_service, name))
        for name in ("health_target", "status", "endpoint_of_running")
    }
    for name, stall in stalls.items():
        monkeypatch.setattr(staging_service, name, stall)
    app = h.client.app

    async def scenario() -> list[float]:
        lags: list[float] = []
        async with async_client(app) as ac:
            url = API_BASE + staging_url(h)
            for name, method, path in (
                ("health_target", "GET", url),
                ("status", "GET", url),
                ("endpoint_of_running", "POST", url + "/mcp"),
            ):
                stall = stalls[name]
                stall.entered_at = None

                async def slow(method: str = method, path: str = path) -> httpx.Response:
                    return await ac.request(method, path, headers=_auth(h), json={})

                res, pinged, lag = await served_during(stall, slow, lambda: live(ac))
                assert pinged.status_code == 200 and res.status_code in (200, 406)
                assert res.elapsed.total_seconds() >= STALL_SECONDS
                lags.append(lag)
            # more traffic on the same client; then the shutdown closes it
            for _ in range(3):
                await ac.post(url + "/mcp", headers=_auth(h), json={})
        held = app.state.staging_http.client
        assert not held.is_closed
        await staging_http.close_staging_client(app.state)
        assert held.is_closed and app.state.staging_http is None
        return lags

    # the stubs sleep, so a status probe + mcp calls make several slow requests
    lags = asyncio.run(scenario())
    assert all(lag < BUDGET_SECONDS for lag in lags), lags
    assert all(s.calls >= 1 for s in stalls.values())
    assert len(built) == 1  # one client for the health probe and every proxied request
    assert received and all("cookie" not in r.headers for r in received)  # nothing carried over


def test_p1_4_a_client_for_another_loop_or_transport_is_replaced_not_reused() -> None:
    state = SimpleNamespace(staging_transport=httpx.MockTransport(lambda r: httpx.Response(200)))

    async def one() -> httpx.AsyncClient:
        first = await staging_http.staging_client(state)  # type: ignore[arg-type]
        assert await staging_http.staging_client(state) is first  # type: ignore[arg-type]
        state.staging_transport = httpx.MockTransport(lambda r: httpx.Response(204))
        second = await staging_http.staging_client(state)  # type: ignore[arg-type]
        assert second is not first and first.is_closed  # same loop: the old one is closed
        return second

    second = asyncio.run(one())

    async def other_loop() -> httpx.AsyncClient:
        return await staging_http.staging_client(state)  # type: ignore[arg-type]

    third = asyncio.run(other_loop())
    assert third is not second  # a new loop: the client opened on the first one is not reused


def test_p1_4_shutdown_closes_the_staging_client() -> None:
    state = SimpleNamespace()

    async def scenario() -> httpx.AsyncClient:
        held = await staging_http.staging_client(state)  # type: ignore[arg-type]
        await close_app_resources(state)
        return held

    assert asyncio.run(scenario()).is_closed
