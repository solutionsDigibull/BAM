# Performance benchmarks

Reusable, offline, stdlib-or-server-venv-only scripts in `scripts/perf/` that measure a specific
pattern rather than a whole deployment. They exist so a performance claim ("this reduces blocking",
"this reuses connections") has a number behind it instead of being asserted, and so the next session
doesn't need to re-derive the same measurement from scratch (reconciliation goal, performance mandate:
"increasing limits alone is not optimization").

## `bench_event_loop_blocking.py`

What a blocking call inside an `async def` Temporal activity costs a concurrent coroutine (a
heartbeat, another activity's I/O), compared to the same call run via `asyncio.to_thread`. This is the
pattern behind the event-loop-hygiene fixes in `ast_gate.py`, `start_waiting.py` and
`cognee_backend.py` (see CHANGELOG.md's "Workers" entries).

```bash
python3 scripts/perf/bench_event_loop_blocking.py              # 200ms of simulated blocking work
python3 scripts/perf/bench_event_loop_blocking.py --work-ms 50
```

Measured result (200ms of work, this host): the direct call delivers **0** heartbeat ticks — the
entire 200ms is one gap, since the event loop runs nothing else while the blocking call has it. The
same work via `asyncio.to_thread` delivers heartbeat ticks at the expected ~10ms cadence (longest gap
~11ms). Applied to a real Temporal activity: a blocking call long enough to approach the activity's
heartbeat timeout can trip it even though the activity is still making progress, because the heartbeat
coroutine never got to run.

## `bench_http_client_reuse.py`

What building a new `httpx.Client` per call costs compared to one client shared for the worker
process's lifetime — the pattern behind `shared_client()` (`workers/sbam_workers/llm/http.py`) and
`shared_registry()` (`workers/sbam_workers/commit/activities.py`). Needs `httpx` (a server dependency):

```bash
cd server && uv run python3 ../scripts/perf/bench_http_client_reuse.py           # 2000 simulated calls
cd server && uv run python3 ../scripts/perf/bench_http_client_reuse.py --calls 500
```

Measured result (2000 calls, this host): per-call construction and teardown costs **~3.6us** per call
on average, ~7.1 seconds across the batch — before any request is sent, and on top of discarding any
kept-alive connection to the real server each time, which this benchmark doesn't even measure (no
network). The shared client pays this cost once per worker process instead of once per call.

## `bench_storage_backend_cache.py`

What building a new boto3 S3 client per call costs compared to one client cached for the worker
process's lifetime — the pattern behind `@lru_cache(maxsize=1)` on the ~24 activity-level
`_storage()`/`_settings()` factories wrapping `make_backend()` (`repo_fetch/activity.py`,
`certify/workflow.py`, `certify/reuse_step.py`, `build/image_stage.py`, `build/server_stage.py`,
`build/ui_stage.py`, and others), and `storage/router.py`'s per-app `request.app.state` cache. Needs
`boto3` (a server dependency):

```bash
cd server && uv run python3 ../scripts/perf/bench_storage_backend_cache.py            # 200 simulated calls
cd server && uv run python3 ../scripts/perf/bench_storage_backend_cache.py --calls 500
```

Measured result (200 calls, this host): per-call construction costs **~2.5ms** per call on average
(~0.5s across the batch) — before any S3 request is sent. The cached client pays this cost once per
worker process instead of once per activity invocation, a ~220-280x difference in this measurement. A
2026-12-12 audit of every `make_backend(` call site (reconciliation session) found 24 of ~28 already
cache the result one way or another; this benchmark gives that pattern a number.

## Adding another one

One file per pattern, stdlib-only unless the pattern is specific to a library already in
`server/pyproject.toml` (say so in the docstring and guard the import, see
`bench_http_client_reuse.py`). Print what was measured and the headline number; don't assert a
percentage improvement without printing the two numbers it came from.
