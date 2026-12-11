"""The shared `httpx.AsyncClient` of the sandbox egress collector's HTTP endpoint.

One client per event loop and process, created on first use and reused, so the egress check that
runs after every certifying sandbox test keeps its connection alive instead of building an SSL
context and a socket from scratch each time. Same pattern as `llm/http.py`'s shared client, kept
separate because this one talks to a different, unrelated endpoint (`compose/sandbox-host`'s
read-only egress API, not Bifrost) and its own timeout/limits should never drift with the LLM
path's. An `httpx.AsyncClient` belongs to the loop that first used it, so clients are keyed by loop;
a client of a loop that has since closed is dropped. Tests inject their own through
`HttpEgressReader(client=...)`.
"""

import asyncio

import httpx

LIMITS = httpx.Limits(max_connections=8, max_keepalive_connections=4)

_clients: dict[int, tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = {}


def shared_client() -> httpx.AsyncClient:
    """The running loop's client. Call from a coroutine."""
    loop = asyncio.get_running_loop()
    for key, (owner, _) in list(_clients.items()):
        if owner.is_closed():  # its sockets died with it; nothing to await
            del _clients[key]
    held = _clients.get(id(loop))
    if held is None or held[0] is not loop or held[1].is_closed:
        held = _clients[id(loop)] = (loop, httpx.AsyncClient(limits=LIMITS))
    return held[1]


async def close_shared_client() -> None:
    """Close the running loop's client (worker shutdown). The next call builds a new one."""
    held = _clients.pop(id(asyncio.get_running_loop()), None)
    if held is not None:
        await held[1].aclose()
