"""`core.shared_http`: one client per (app, purpose, loop), reused across calls and closed only
once, the pattern `core.health`'s keycloak check and `preflight.checks`'s bifrost probes now use
instead of building a new `httpx.AsyncClient` on every readiness/preflight check."""

import asyncio

import httpx
from sbam_api.core.shared_http import close_shared_client, shared_client
from starlette.datastructures import State


def test_one_client_is_reused_within_a_loop() -> None:
    state = State()
    built = []

    def build() -> httpx.AsyncClient:
        built.append(1)
        return httpx.AsyncClient()

    async def go() -> None:
        first = shared_client(state, "x", build)
        assert shared_client(state, "x", build) is first
        await close_shared_client(state, "x")

    asyncio.run(go())
    assert built == [1]


def test_different_attributes_never_share_a_client() -> None:
    state = State()

    async def go() -> None:
        a = shared_client(state, "a", httpx.AsyncClient)
        b = shared_client(state, "b", httpx.AsyncClient)
        assert a is not b
        await close_shared_client(state, "a")
        await close_shared_client(state, "b")

    asyncio.run(go())


def test_close_closes_it_and_the_next_call_builds_a_new_one() -> None:
    state = State()

    async def go() -> None:
        first = shared_client(state, "x", httpx.AsyncClient)
        await close_shared_client(state, "x")
        assert first.is_closed
        second = shared_client(state, "x", httpx.AsyncClient)
        assert second is not first and not second.is_closed
        await close_shared_client(state, "x")
        await close_shared_client(state, "x")  # closing twice, or an attribute never set, is fine

    asyncio.run(go())


def test_closing_an_unset_attribute_is_a_no_op() -> None:
    async def go() -> None:
        await close_shared_client(State(), "never_built")

    asyncio.run(go())


def test_a_closed_loops_client_is_dropped_not_reused() -> None:
    state = State()
    clients: list[httpx.AsyncClient] = []

    async def grab() -> None:
        clients.append(shared_client(state, "x", httpx.AsyncClient))

    asyncio.run(grab())
    asyncio.run(grab())
    assert clients[0] is not clients[1]
