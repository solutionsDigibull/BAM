"""One `httpx.AsyncClient` per (app, purpose, event loop), reused instead of built per call.

`httpx.AsyncClient()` builds an SSL context and a TCP connection on first request. A check that
runs often (a readiness probe, a preflight probe) should keep one open instead of paying that cost
every time. Mirrors `staging.http`'s per-app shared client, generalized so more than one caller can
use it: each gets its own `attribute` name on `app.state`, so one target's timeout or limits can
never drift onto another's.

A client belongs to the loop that first used it. Tests may run requests on their own loop, so a
client from another loop is replaced, not reused; its sockets died with that loop, so there is
nothing to await closing.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

import httpx
from starlette.datastructures import State


@dataclass(frozen=True)
class _Held:
    loop: asyncio.AbstractEventLoop
    client: httpx.AsyncClient


def shared_client(
    state: State, attribute: str, build: Callable[[], httpx.AsyncClient]
) -> httpx.AsyncClient:
    """`state`'s client under `attribute`, building and storing one on first use or loop change."""
    loop = asyncio.get_running_loop()
    held: _Held | None = getattr(state, attribute, None)
    if held is None or held.loop is not loop or held.client.is_closed:
        held = _Held(loop, build())
        setattr(state, attribute, held)
    return held.client


async def close_shared_client(state: State, attribute: str) -> None:
    """Shutdown: close the client under `attribute` if it belongs to the running loop."""
    held: _Held | None = getattr(state, attribute, None)
    if held is None:
        return
    setattr(state, attribute, None)
    if held.loop is asyncio.get_running_loop() and not held.client.is_closed:
        await held.client.aclose()
