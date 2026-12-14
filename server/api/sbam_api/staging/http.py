"""The staging proxy's HTTP client: one per app, not one per request (audit P1-4 / P1-7).

`httpx.AsyncClient()` builds an SSL context on construction (about 5 ms) and a new TCP connection
per request. The status probe and every proxied MCP message of a workflow's container used to pay
both. The client is built on first use, kept on `app.state`, and closed at shutdown by
`core.lifecycle.close_app_resources`. Timeouts are per request, so it serves both callers.

Two things differ from a client per call, and are handled here:

* Cookies. A client keeps the cookies a server sets and sends them to that server on later
  requests, for whoever makes them. The proxy forwards only a fixed set of headers; a cookie jar
  would add a header that bypasses that list and could hand one FDE's cookie to another. The jar
  here accepts no cookie at all.
* The event loop. Connections belong to the loop that opened them. Under the server there is one
  loop; tests may run each request on its own. A client built on another loop (or for another test
  transport) is replaced, not reused.
"""

import asyncio
from dataclasses import dataclass
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any

import httpx
from starlette.datastructures import State

_ATTRIBUTE = "staging_http"


@dataclass(frozen=True)
class _Held:
    loop: asyncio.AbstractEventLoop
    transport: Any
    client: httpx.AsyncClient


def _build(transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    jar = CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))  # accepts and sends no cookie
    return httpx.AsyncClient(transport=transport, follow_redirects=False, cookies=jar)


async def staging_client(state: State) -> httpx.AsyncClient:
    """The app's client. `state.staging_transport` lets a test stand in for the container."""
    loop = asyncio.get_running_loop()
    transport = getattr(state, "staging_transport", None)
    held: _Held | None = getattr(state, _ATTRIBUTE, None)
    if held is not None and held.loop is loop and held.transport is transport:
        return held.client
    client = _build(transport)
    setattr(state, _ATTRIBUTE, _Held(loop, transport, client))  # before any await: no second build
    if held is not None and held.loop is loop:
        await held.client.aclose()
    return client


async def close_staging_client(state: State) -> None:
    """Shutdown: close the client if it belongs to the running loop (another loop is gone)."""
    held: _Held | None = getattr(state, _ATTRIBUTE, None)
    if held is None:
        return
    setattr(state, _ATTRIBUTE, None)
    if held.loop is asyncio.get_running_loop():
        await held.client.aclose()
