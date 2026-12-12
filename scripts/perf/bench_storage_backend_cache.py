#!/usr/bin/env python3
"""Measures what building a new boto3 S3 client per call costs compared to one cached client reused
for every call — the pattern behind the `@lru_cache(maxsize=1)` wrapper now on every activity-level
`_storage()`/`_settings()` factory (`repo_fetch/activity.py`, `certify/workflow.py`,
`certify/reuse_step.py`, `build/image_stage.py`, `build/server_stage.py`, `build/ui_stage.py`, and
~20 more `sbam_workers.*` wiring functions) and on `storage/router.py`'s per-app `request.app.state`
cache in front of `make_backend()`.

`boto3.client("s3", ...)` allocates its own botocore session, credential resolution chain and
connection pool before any request is sent; a Temporal worker process calls its activity wiring
function once per activity invocation (not once per process), so rebuilding the client on every
invocation of a frequently-run activity (ingest/parsing, certify, build) repeats that setup cost on
every call instead of once. No network needed: this only measures client construction, never an
actual S3 request.

Needs `boto3` (a server dependency, not stdlib): run via `cd server && uv run python3
../scripts/perf/bench_storage_backend_cache.py [--calls N]`.
"""

from __future__ import annotations

import argparse
import time

try:
    import boto3
except ImportError:
    raise SystemExit(
        "needs boto3: run via "
        "`cd server && uv run python3 ../scripts/perf/bench_storage_backend_cache.py`"
    ) from None


def _per_call_construction(n: int) -> float:
    start = time.perf_counter()
    for _ in range(n):
        boto3.client("s3", endpoint_url="http://127.0.0.1:0")
    return time.perf_counter() - start


def _cached_construction(n: int) -> float:
    start = time.perf_counter()
    boto3.client("s3", endpoint_url="http://127.0.0.1:0")
    return (time.perf_counter() - start) / max(
        n, 1
    )  # amortized per call, for a fair ratio


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--calls", type=int, default=200, help="simulated activity-invocation count"
    )
    args = parser.parse_args()
    n = args.calls
    per_call = _per_call_construction(n)
    cached = _cached_construction(n)
    print(f"{n} calls:")
    print(
        f"  new boto3.client('s3', ...) per call: {per_call * 1000:.1f}ms total, "
        f"{per_call / n * 1e6:.1f}us/call construction overhead"
    )
    print(
        f"  one cached client, reused: {cached * n * 1000:.3f}ms total "
        f"(amortized over {n} calls)"
    )
    if per_call > 0 and cached > 0:
        print(f"  ratio: {per_call / (cached * n):.1f}x")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
