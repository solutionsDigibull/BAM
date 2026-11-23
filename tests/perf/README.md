# Performance tests (E15.4, #138)

k6 scenarios for the release performance targets in PLAN §28 "Release acceptance targets"
(`docs/plan/06-mvp-dod-delivery-release.md`) and issue #138. Every target lives in
[`lib/targets.js`](lib/targets.js) and is encoded in each script's `options.thresholds`, so a breach
makes `k6 run` exit non-zero (99). Nothing here is wired into CI yet.

| ID | Script | What it does | Threshold (fails the run) |
|---|---|---|---|
| T01 | `scenarios/t01-interactive.js` | 10 VUs for 15 min, weighted mix of 12 FDE read endpoints; the workbench screens' calls are tagged `screen:workbench` | `http_req_duration{scenario:interactive}` p95 < 500 ms; `http_req_duration{screen:workbench}` p95 < 500 ms (PROVISIONAL); `http_req_failed` < 1%; 0 × 5xx; checks > 99% |
| T02 | `scenarios/t02-grid.js` | The workbench's two parallel loads (ISATVON schema + `macro-skills` tree), first iteration tagged `cache:cold`. Seed the workflow with `seed/perf_seed.py` | `grid_load_ms` p95 < 2000 ms; `http_req_duration{scenario:grid}` p95 < 2000 ms; tree has ≥ 500 Sub-Skills; every Sub-Skill within the runner's loop limits |
| T03/T04 | `scenarios/t03-t04-parallel-builds.js` | One `generate` call with 5 Sub-Skills; polls `builds` for the running and `queued` counts and reads the `timeline` stage timings at the end. Needs a real LLM and a sandbox host (perf VM) | `build_gates_s` max < 300 s; `build_sandbox_promptfoo_s` max < 600 s; `builds_running_max` ≤ 4; `build_queued_then_ran` = 100%; `build_not_failed` = 100%; correction attempts ≤ 2; checks = 100% |
| T05 | `scenarios/t05-ingestion.js` | On a fresh project (`perf_seed.py --stage project`), 20 VUs each announce and tus-upload one unique 15 MB synthetic `.txt`; the run ends once all are PARSED. With `KNOWLEDGE=1` it then starts processing (`POST pipeline/start`) and waits for knowledge READY | every upload accepted; every document PARSED; < 1% failed requests; 0 × 5xx |
| T06 | `selftest/run_t06.sh` | T01 against a local stub with 800 ms latency, T02 at 2500 ms, and T03/T04 on the stub's recorded builds (`selftest/t03_builds.json`) | T01/T02 breaches exit 99; the 0 ms T01 control and the T03/T04 run exit 0 |

The endpoints and the files they come from are listed at the top of each script.

## Why these numbers

- **API p95 ≤ 500 ms**: PLAN §28 "API p95: ≤ 500 ms for interactive endpoints"; #138 T01.
- **Error rate < 1%** and **no 5xx**: #138 T01 and the safety checks "Error rate < 1% during load"
  and "No 5xx or tenant leakage under concurrency".
- **Grid ≤ 2 s for 500 Sub-Skills**: PLAN §28 "ISATVON grid load ≤ 2 s for 500 Sub-Skills"; #138 T02.
- **10 users**: PLAN §28 "≥ 10 concurrent users (MVP)".
- **20 × 15 MB, all PARSED**: PLAN §28 "(20 files × 15 MB maximum)"; #138 T05.
- **Gates ≤ 5 min, sandbox + Promptfoo ≤ 10 min, 4 parallel builds**: PLAN §28; #138 T03/T04.
- **Workbench screens ≤ 500 ms p95: PROVISIONAL.** #138's 2026-11-18 update asks for workbench screen
  timings, but no number is agreed (asked on #138). Until one is, the screens' data calls (the
  workbench snapshot) use PLAN §28's interactive API p95.
- **Runner loop limits** (#138 update 2026-11-18), as checks, not timings: at most 2 correction
  attempts per build cycle, then NEEDS_FDE_REVIEW (`MAX_CORRECTIONS`,
  `server/contracts/sbam_contracts/build.py:20`); `max_iterations` within 1-10 (TD §10, ADR 0010 O-20);
  a sandbox case may run `max_iterations × 2 × budget_ms`, at least 60 s and at most the 300 s policy,
  and the runner at most 18 min (ADR 0023 §13). `lib/targets.js` `TARGETS.runner` and
  `caseLimitSeconds`.

## T03/T04: what the API gives

- **One pipeline, 4 slots.** Builds start with one `POST .../workflows/{w}/generate {sub_skill_ids}`
  call; the ProjectPipeline runs at most `plan.max_parallel` of them at once (`MAX_PARALLEL_BUILDS` = 4,
  env `BUILD_MAX_PARALLEL`, 1-16). The limit is **per pipeline, not global**: two workflows building at
  the same time do not share 4 slots. So T04 sends 5 ids in one call.
- **Queued** is the API's own stage (#1020): `generate` moves every chosen Sub-Skill to `BUILDING`,
  and `GET .../builds` reports `stage: "queued"` for one the scheduler has not started yet. The script
  asserts one was seen queued, that it started only after another build stopped, and did not fail.
- **Gate time** comes from the timeline's `stages` (server start and end timestamps): per build
  attempt, the sum of `finished_at - started_at` over `ast_gate`, `static_gate`, `import_gate` and
  `compliance_gates`. **Sandbox + Promptfoo** is each `run_sandbox_tests` stage. `POLL_S` only sets how
  often `builds` is read for the running/queued counts.
- **Not runnable locally**: under the LLM mock, `sbam-codegen` and `sbam-testgen` only replay recorded
  answers, so builds stop early. It needs the perf VM (real LLM, sandbox host). Locally,
  `init_check.mjs` and `k6 inspect` prove it loads and carries its thresholds.

## Seeding the 500-Sub-Skill workflow (T02)

The API cannot create Sub-Skills (they come from the LLM breakdown), so `seed/perf_seed.py` writes
them the way the real code does: through the tenant-scoped repositories and the state-machine
service, along project → knowledge READY → SOW approved → Workflow (ISATVON_REVIEW) → Macro Skills →
Sub-Skills (validated). No raw SQL, no product API. Each Sub-Skill is a renamed copy of the ISA14
MS01.1 sample with no data links, so the DAG is valid. The project is created in the tenant of the
FDE the run logs in as, and that FDE is assigned to it. It refuses a `DATABASE_URL` or prefix
containing `prod`, returns the same ids for the same `--prefix`, and `--cleanup` archives the
project. `--stage project` stops after the project and its member (no knowledge, SOW or
workflow): the fresh project T05 needs, because uploads into a project that already has knowledge
start no new knowledge build. `server/tests/unit/test_e15_4_perf_seed.py` runs both stages on
SQLite.

```bash
cd server
DATABASE_URL=postgresql+psycopg://... uv run python ../tests/perf/seed/perf_seed.py \
  --member-email perf-fde@example.com --prefix perf-t02          # prints PROJECT_ID / WORKFLOW_ID
DATABASE_URL=... uv run python ../tests/perf/seed/perf_seed.py \
  --member-email perf-fde@example.com --prefix perf-t05-1 --stage project   # prints PROJECT_ID
DATABASE_URL=... uv run python ../tests/perf/seed/perf_seed.py \
  --member-email perf-fde@example.com --prefix perf-t02 --cleanup
```

## Configuration (env only)

| Var | Used by | Meaning |
|---|---|---|
| `BASE_URL` | all | API origin, e.g. `https://bam-perf.internal`. Routes are under `API_PREFIX` (default `/api/v1`). Call the API, not the portal's `/api/proxy`, which needs a browser session cookie. |
| `PROJECT_ID` | all | A synthetic perf project the login user is assigned to. T05 needs a **fresh** one: no documents (20 active files per project), no knowledge, no workflow (`perf_seed.py --stage project`). |
| `WORKFLOW_ID` | T01, T02 | A workflow of that project. For T02 it must have ≥ 500 Sub-Skills. |
| `TOKEN` | all | A Keycloak access token (aud `sbam-api`). The realm issues 300 s tokens, so use it only for runs under ~4 min (T02, T06). |
| `LOGIN_USER`, `LOGIN_PASSWORD`, `KEYCLOAK_URL`, `WEB_URL` | all | Instead of `TOKEN`: each VU logs in the way the portal does (authorization code + PKCE on client `sbam-fde`; `KEYCLOAK_URL` is the realm URL, `WEB_URL` the portal origin used for the registered redirect URI) and refreshes its own token. Password grants are disabled on `sbam-fde`. Use this for T01 (15 min). |
| `TUS_URL` | T05 | Overrides the `tus_endpoint` the API hands out. |
| `KNOWLEDGE` | T05 | `1` also runs the knowledge build after PARSED. **`KNOWLEDGE=1` runs a real knowledge build: use the mock stack or the perf VM with LLM budgets set.** 300 MB of text through Cognee on a paid model is real spend, and most of Cognee's extraction calls do not reach `llm_calls` (2026-11-23 laptop re-run). Off by default. |
| `VUS`, `DURATION`, `ITERATIONS`, `THINK_S`, `MIN_SUB_SKILLS`, `FILES`, `FILE_BYTES` | various | Overrides for short runs and the self-test. Do not change them for a release run. |

**Production guard.** Every script stops before any request if `BASE_URL`, `KEYCLOAK_URL`, `WEB_URL`
or `TUS_URL` contains `prod` (any case). Use a synthetic tenant, project and user only.

## Running against a deployed environment

```bash
export BASE_URL=https://bam-perf.internal PROJECT_ID=... WORKFLOW_ID=...
export LOGIN_USER=perf-fde LOGIN_PASSWORD=... KEYCLOAK_URL=https://kc.perf.internal/realms/bullm WEB_URL=https://bam-perf.internal

k6 run --summary-export=perf-t01.json tests/perf/scenarios/t01-interactive.js
k6 run --summary-export=perf-t02.json tests/perf/scenarios/t02-grid.js
k6 run --summary-export=perf-t05.json -e PROJECT_ID=<fresh --stage project project> tests/perf/scenarios/t05-ingestion.js
k6 run --summary-export=perf-t03.json -e WORKFLOW_ID=<workflow waiting for Generate> tests/perf/scenarios/t03-t04-parallel-builds.js
```

Keep each summary JSON plus a Grafana snapshot of the run window as the release evidence (#138 outputs).

## Self-test (T06) and checks without k6

```bash
bash tests/perf/selftest/run_t06.sh        # needs k6 (or K6=/path/to/k6); exits 0 when all 3 runs behave
node tests/perf/selftest/init_check.mjs    # no k6: stubs k6/*, loads every scenario, asserts thresholds + guard
for f in tests/perf/lib/*.js tests/perf/scenarios/*.js; do node --check "$f"; done
for f in tests/perf/scenarios/*.js; do k6 inspect -e BASE_URL=http://127.0.0.1:1 -e TOKEN=x -e PROJECT_ID=p -e WORKFLOW_ID=w "$f" >/dev/null; done
```

`selftest/slow_server.py` (Python stdlib, 127.0.0.1 only) answers every `GET /api/v1/...` after
`--latency-ms` and returns a 500-Sub-Skill tree for `.../macro-skills`. `init_check.mjs` proves the
scripts load and carry the thresholds; only `run_t06.sh` with a real k6 proves the exit code.

## Not covered yet

- **T03/T04 on a laptop**: they need a real LLM and a sandbox host (the perf VM); see above.
- **Workbench screen timing** is PROVISIONAL (500 ms, the API target) until the owner sets a number.
- **"SOW ≤ 5 min after knowledge READY"**: the update says the SOW timing predates the workflow
  pivot. T05 records `knowledge_ready_s` but has no threshold on it.
- **Grid render time**: T02 measures the data half. "+ render" needs a browser run (k6 browser or
  Playwright) on the workbench screen.
- **Tenant leakage under concurrency** is only covered indirectly (project reads must answer 200 for
  the assigned user). A second-tenant VU that expects 404 is not written yet.
- **Baselines**: the thresholds are release targets, not measured numbers. Measure them on the
  prod-like deploy VM (same image digests as the release, obs profile on) before trusting a breach.
- **Fixtures**: the perf user is an existing Keycloak FDE (users belong to one tenant); the seed uses
  that FDE's tenant. T02 still fails its check on a smaller workflow rather than pass on it.
- **CI job**: none (`.github/**` was not touched).
