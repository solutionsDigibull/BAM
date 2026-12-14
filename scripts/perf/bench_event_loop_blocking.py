#!/usr/bin/env python3
"""Measures what a blocking call inside an `async def` Temporal activity costs a concurrent
coroutine (a heartbeat, another activity's I/O), compared to the same call via `asyncio.to_thread`.

Stdlib only, no network or database needed. This is the pattern behind the shutdown/blocking-call
fixes in CHANGELOG.md's "Workers" entries (`ast_gate.py`, `start_waiting.py`, `cognee_backend.py`):
a synchronous SQLAlchemy read, file write or other blocking call made directly inside an `async def`
runs on the event-loop thread and stalls every other coroutine for its whole duration; the same call
via `asyncio.to_thread` runs on a worker thread and leaves the loop free.

    python3 scripts/perf/bench_event_loop_blocking.py [--work-ms N]
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import time


def blocking_work(seconds: float) -> None:
    """Stands in for a synchronous SQLAlchemy read, file write or similar blocking call."""
    time.sleep(seconds)


async def _heartbeat(
    ticks: list[float], stop: asyncio.Event, interval: float = 0.01
) -> None:
    start = time.perf_counter()
    while not stop.is_set():
        await asyncio.sleep(interval)
        ticks.append(time.perf_counter() - start)


async def _run(work_seconds: float, *, via_thread: bool) -> list[float]:
    ticks: list[float] = []
    stop = asyncio.Event()
    heartbeat = asyncio.create_task(_heartbeat(ticks, stop))
    if via_thread:
        await asyncio.to_thread(blocking_work, work_seconds)
    else:
        blocking_work(work_seconds)
    stop.set()
    await heartbeat
    return ticks


def _gap_stats(ticks: list[float]) -> tuple[int, float]:
    """(tick count, longest gap between consecutive ticks). The heartbeat's own interval is 10ms,
    so a much larger gap means something else held the event loop while it waited."""
    if len(ticks) < 2:
        return len(ticks), float("inf")
    gaps = [b - a for a, b in itertools.pairwise(ticks)]
    return len(ticks), max(gaps)


async def main_async(work_seconds: float) -> int:
    before = await _run(work_seconds, via_thread=False)
    after = await _run(work_seconds, via_thread=True)
    b_count, b_gap = _gap_stats(before)
    a_count, a_gap = _gap_stats(after)
    print(f"blocking call directly in async def ({work_seconds * 1000:.0f}ms of work):")
    print(f"  heartbeat ticks delivered: {b_count}, longest gap: {b_gap * 1000:.1f}ms")
    print(f"blocking call via asyncio.to_thread ({work_seconds * 1000:.0f}ms of work):")
    print(f"  heartbeat ticks delivered: {a_count}, longest gap: {a_gap * 1000:.1f}ms")
    if b_count == 0:
        print(
            "\nthe direct call delivers zero heartbeat ticks: the whole block is one gap, "
            "the event loop never runs anything else for its entire duration."
        )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--work-ms", type=float, default=200.0, help="simulated blocking call, ms"
    )
    args = parser.parse_args()
    return asyncio.run(main_async(args.work_ms / 1000.0))


if __name__ == "__main__":
    raise SystemExit(main())
