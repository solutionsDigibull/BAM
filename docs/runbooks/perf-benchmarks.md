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

## Adding another one

One file per pattern, stdlib-only unless the pattern is specific to a library already in
`server/pyproject.toml` (say so in the docstring and guard the import, see
`bench_http_client_reuse.py`). Print what was measured and the headline number; don't assert a
percentage improvement without printing the two numbers it came from.
