"""Helpers for the "the event loop is not blocked" tests (audit P1-4).

A stub stands in for the blocking dependency and sleeps 0.3 s. If the route runs it on the event
loop, nothing else is served for those 0.3 s; if it runs in a worker thread, a concurrent request
is answered at once. The stub notes when it was entered, so the measurement starts there and does
not depend on how long authentication took before the handler reached it.
"""

import asyncio
import functools
import threading
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

STALL_SECONDS = 0.3
BUDGET_SECONDS = 0.15  # a trivial request must be answered within this while the stub sleeps


class Stall:
    """Wrap `real` so that each call sleeps `STALL_SECONDS` first (a blocking round trip)."""

    def __init__(self, real: Callable[..., Any] | None = None) -> None:
        self.real = real
        self.entered_at: float | None = None
        self.calls = 0
        self.threads: set[int] = set()
        self._lock = threading.Lock()

    def __get__(self, obj: object, owner: type | None = None) -> Any:
        """So that a Stall can replace a method (it then receives `self` like the original)."""
        return self if obj is None else functools.partial(self, obj)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            self.calls += 1
            self.threads.add(threading.get_ident())
            if self.entered_at is None:
                self.entered_at = time.perf_counter()
        time.sleep(STALL_SECONDS)
        return self.real(*args, **kwargs) if self.real is not None else None


async def served_during(
    stall: Stall,
    slow: Callable[[], Awaitable[Any]],
    ping: Callable[[], Awaitable[Any]],
    *,
    timeout: float = 10.0,
) -> tuple[Any, Any, float]:
    """Run `slow` and, once its stub is entered, `ping`. Returns (slow result, ping result, seconds
    from the stub's entry to the ping being answered)."""

    async def probe() -> tuple[Any, float]:
        while stall.entered_at is None:
            await asyncio.sleep(0.002)
        answer = await ping()
        assert stall.entered_at is not None
        return answer, time.perf_counter() - stall.entered_at

    async def run() -> tuple[Any, tuple[Any, float]]:
        answered, probed = await asyncio.gather(slow(), probe())
        return answered, probed

    result, (pinged, lag) = await asyncio.wait_for(run(), timeout)
    return result, pinged, lag


def async_client(app: Any) -> httpx.AsyncClient:
    """In-process client on the same app (no lifespan, like the TestClient without `with`)."""
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)  # a 500, not a raise
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def live(client: httpx.AsyncClient) -> httpx.Response:
    return await client.get("/health/live")
