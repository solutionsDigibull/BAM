"""The shared `httpx.AsyncClient` of the production LLM path (Bifrost chat, the CLI sidecar).

One client per event loop and process, created on first use and reused, so calls keep their
connections alive instead of building an SSL context and a socket for every request. An
`httpx.AsyncClient` belongs to the loop that first used it, so clients are keyed by loop; a client
of a loop that has since closed is dropped. Tests inject their own through `LlmClient(http=...)`.

Every request still passes its own timeout and headers. The cookie jar is cleared after each
response: one client serves every tenant, so no reply may set a cookie that rides on a later call.
"""

import asyncio

import httpx

LIMITS = httpx.Limits(max_connections=32, max_keepalive_connections=16)
# Per-request timeouts (WorkerSettings.llm_timeout_seconds) override the read/write/pool part.
TIMEOUT = httpx.Timeout(120.0, connect=10.0)

_clients: dict[int, tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = {}


def _build() -> httpx.AsyncClient:
    client = httpx.AsyncClient(limits=LIMITS, timeout=TIMEOUT)

    async def _forget_cookies(_: httpx.Response) -> None:
        client.cookies.clear()

    client.event_hooks["response"].append(_forget_cookies)
    return client


def shared_client() -> httpx.AsyncClient:
    """The running loop's client. Call from a coroutine."""
    loop = asyncio.get_running_loop()
    for key, (owner, _) in list(_clients.items()):
        if owner.is_closed():  # its sockets died with it; nothing to await
            del _clients[key]
    held = _clients.get(id(loop))
    if held is None or held[0] is not loop or held[1].is_closed:
        held = _clients[id(loop)] = (loop, _build())
    return held[1]


async def close_shared_client() -> None:
    """Close the running loop's client (worker shutdown). The next call builds a new one."""
    held = _clients.pop(id(asyncio.get_running_loop()), None)
    if held is not None:
        await held[1].aclose()
