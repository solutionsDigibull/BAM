#!/usr/bin/env python3
"""Measures what building a new httpx.Client per call costs compared to one shared client reused for
every call — the pattern behind `shared_client()` (workers/sbam_workers/llm/http.py) and
`shared_registry()` (workers/sbam_workers/commit/activities.py).

No network needed: constructing an httpx.Client allocates a connection pool and transport before any
request is sent, and closing it on every call also throws away any kept-alive TCP connection to the
real server, forcing a fresh TCP (and for Bifrost, TLS) handshake on the next call — a cost this
benchmark does not even measure, since it never contacts a server.

Needs `httpx` (a server dependency, not stdlib): run via `cd server && uv run python3
../scripts/perf/bench_http_client_reuse.py [--calls N]`.
"""

from __future__ import annotations

import argparse
import time

try:
    import httpx
except ImportError:
    raise SystemExit(
        "needs httpx: run via "
        "`cd server && uv run python3 ../scripts/perf/bench_http_client_reuse.py`"
    ) from None


def _per_call_construction(n: int) -> float:
    start = time.perf_counter()
    for _ in range(n):
        client = httpx.Client(base_url="http://127.0.0.1:0", timeout=5.0)
        client.close()
    return time.perf_counter() - start


def _shared_construction(n: int) -> float:
    start = time.perf_counter()
    client = httpx.Client(base_url="http://127.0.0.1:0", timeout=5.0)
    client.close()
    return (time.perf_counter() - start) / max(
        n, 1
    )  # amortized per call, for a fair ratio


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--calls", type=int, default=2000, help="simulated call count")
    args = parser.parse_args()
    n = args.calls
    per_call = _per_call_construction(n)
    shared = _shared_construction(n)
    print(f"{n} calls:")
    print(
        f"  new httpx.Client() + close() per call: {per_call * 1000:.1f}ms total, "
        f"{per_call / n * 1e6:.1f}us/call construction+teardown overhead"
    )
    print(
        f"  one shared client, reused: {shared * n * 1000:.3f}ms total (amortized over {n} calls)"
    )
    print(
        f"\nthe per-call pattern spends {per_call * 1000:.1f}ms of every {n}-call batch on "
        "client construction/teardown alone, before any request, and discards any kept-alive "
        "connection to the real server each time. The shared client pays this cost once per "
        "worker process."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
