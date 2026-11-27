# CPU / RAM performance study — Workflow build path (Brain-led, 2026-11-27)

> Goal (user): improve **speed, CPU/RAM efficiency, AND accuracy together**, without weakening the
> retry/resilience that gets output despite failures. Measurement-first. Code at `dev@6737403d`.
> Evidence from grep sweeps B1–B5 (raw in `/tmp/b*out/`) + prior perf run `2026-11-23-laptop.md`.

## 1. What the existing evidence already settles

From `docs/perf/2026-11-23-laptop.md` (i5-1145G7, 4c/8t, Docker Desktop):

| Area | Verdict |
|---|---|
| Interactive API (T01) | Fine — p95 ~target; tail is shared-CPU, not code |
| ISATVON grid 500 Sub-Skills (T02) | Fine — p95 1.3s < 2s |
| Ingestion/parse 20×15MB (T05) | **Not a bottleneck** — parsed <1 min |
| Next.js `web` container | **Largest idle RAM: 2.1 GiB** (next: ClamAV 1.0, Keycloak 0.8, API 0.5) |
| Knowledge/Cognee build | **Heavy + uninstrumented** — cancelled on real LLM; calls not ledgered |
| **Parallel builds + sandbox (T03/T04)** | **Never profiled** — needs perf VM (runtime registry + sandbox host) |

Idle stack ≈ 6.5 GiB total. **The CPU question lives in the build+sandbox fan-out, which has no numbers yet.**

## 2. The build path, by cost (stage timeouts as a work proxy; B5)

Sub-Skill build order & per-stage start-to-close timeout (`pipeline/sub_skill_build.py`):

| Stage | Queue | Timeout | Needs | CPU character |
|---|---|---|---|---|
| **RUN_SANDBOX_TESTS** | TEST | **20 min** | VM (1–2 cpu, 1GB) | **heaviest**; runs generated code's tests in a VM |
| GENERATE_BODIES / TESTS / CORRECT | LLM | 15 min | model | network/IO (mock short-circuits) |
| IMPORT_GATE | BUILD | 15 min | docker/module | **retired for new runs** (wg35-no-import-gate) — no action |
| REPO_ATTACH | BUILD | 15 min | git | clone + scan + overlay (IO+CPU) |
| AST_GATE | BUILD | 10 min | — | in-process `ast.parse`/walk (GIL) |
| STATIC_GATE | BUILD | 10 min | — | **mypy + ruff + bandit subprocesses** |
| COMPLIANCE/REVIEW/CHECK_LIBRARIES/PROMPTFOO | BUILD/LLM/TEST | 5 min | mixed | |
| MANIFEST/RENDER/ASSEMBLE/CERTIFY | BUILD/CERTIFY | 2 min | — | light |

Fan-out: `MAX_PARALLEL_BUILDS = 4` per project pipeline (`BuildScheduler`; env `BUILD_MAX_PARALLEL`,
1..16), **per-project, not global**. Each sandbox run = 1–2 cores. No host-level CPU budget.
Worker concurrency: **Temporal defaults (no `max_concurrent_activities` set → SDK default ~500)**;
sync activities share one hard-coded `ThreadPoolExecutor(max_workers=16)` (bootstrap.py:115).

## 3. Concrete findings (no run needed)

> Correction (BK1-BK5, 2026-11-27): P-1 and P-5 below were first ranked High/Med from reading code only. After checking the code paths they are UNVERIFIED / weak. P-2, P-3, P-4 and P-6 are likewise unmeasured hypotheses; no backend hotspot has been measured.

| ID | Sev | Finding | Evidence |
|---|---|---|---|
| **P-1** | UNVERIFIED / weak | **Cognee double-embeds** each document: Cognee's own chunker over `doc.md` AND relevance `okf.build_chunks`, "so the two rarely share a text" → two embedding passes, few cache hits | `knowledge/cognee_embed.py:11`. BK1-BK5: embeddings go to Bifrost, so this is spend/latency, not local CPU; Cognee's own chunker is internal and SBAM only wraps `embed_text` with an exact-text cache |
| **P-2** | High | **No host/global sandbox-VM CPU budget**; only per-project cap of 4 × (1–2 cpu). N projects × 4 VMs uncapped → host saturation | `BuildScheduler`, `SandboxLimits` |
| **P-3** | High | **Worker activity concurrency unbounded** (SDK default ~500) under a 0.5–1.0-cpu container cap; invites schedule-to-start>120s → *extra* retries | `bootstrap.py:70`; `grafana rules.yaml:121` |
| **P-4** | Med | **`web` container 2.1 GiB idle** — likely dev-mode build; a production build should cut it sharply | prior `docker stats` |
| **P-5** | UNVERIFIED / weak | **No sandbox verdict cache**: identical `(bundle+dataset+runtime)` re-runs the whole VM on every correction/rebuild despite everything being hashed | `executor.verify_inputs`, `sandbox/load.py`. BK1-BK5: certified reuse already skips the sandbox (ADR 0044, `certify/reuse_step.py`); the sandbox only replays a finished run for the same attempt/dataset/workflow/activity; no identical-input re-run path observed, hit rate unmeasured |
| **P-6** | Med | **STATIC_GATE spawns 3 tool subprocesses** (mypy/ruff/bandit) per Sub-Skill per attempt; mypy is the slow one; count uncapped across parallel builds | `gates/toolchain.py`, `static_tools.py` |
| **P-7** | Low | **OCR** rasterizes at 200 DPI + 1 vision call/page for scanned docs (per-page) | `ingest/ocr.py`, `rasterize.py` |
| **P-8** | Info | import gate (heavy docker-per-module) already retired for new runs | `NO_IMPORT_GATE_PATCH` |

## 4. Rust assessment (user asked)

**Wrong lever for this workload.** The sandbox CPU runs the *generated* code's Python tests inside
isolated VMs; the gate CPU is external tools — `ruff` is **already Rust** (banked), the slow one is
`mypy` (Python; a Rust replacement `ty`/`pyrefly` exists but isn't production-ready for strict mode).
SBAM's own Python orchestration is not the hotspot, so a Rust rewrite = huge effort, ~0 sandbox-CPU
gain, fighting the Python/Temporal/Pydantic/SQLAlchemy stack. Revisit only if §5 profiling shows a
specific SBAM-owned CPU-bound function dominating (unlikely). Decision to be confirmed by numbers.

## 5. Measurement plan (safety-bounded; what each needs)

- **Zero-risk / free / no Docker — DO FIRST:** profile the gate toolchain (AST + static mypy/ruff/
  bandit) on the MS01.1 bundle fixture via the gate unit tests with `/usr/bin/time -v` (peak RSS) and
  wall time. Also `test_loaders_perf.py`. Gives per-gate CPU/RAM for one Sub-Skill → ×4 for fan-out.
- **Needs stack (`make up`), go-ahead + recovery point:** one `sandbox-local` run (if
  `make runtime-registry` builds the skill image) for real VM CPU/RAM; idle `docker stats` to confirm
  the 2.1 GiB `web` figure and whether a prod build reduces it.
- **Perf-VM only (prod-like host + budgeted LLM):** the full 4-parallel build (T03/T04) and a real
  Cognee build. Not safely/cheaply runnable on a laptop (mock short-circuits the build; real LLM costs).

## 5b. MEASURED (gate micro-profile, 2026-11-27, this 16-core/15GiB box, no stack)

Real gates on the real MS01.1 bundle (G1, wall time of unit tests, fake DB/ClamAV, ±20%, box lightly swapping):

| Operation | Cost | Note |
|---|---|---|
| **Static gate, one full pass** (mypy+ruff+bandit) | **~1.7–2.0 s** | mypy dominant; bandit only ~0.3 s |
| mypy-strict failure case | ~1.3 s | |
| AST gate (full work) | ~0.15–0.64 s | **negligible** |
| Rasterize 1 PDF page → 200 DPI PNG | ~0.86 s | before the per-page vision call |
| Shrink noisy image under 5 MB | ~2.0 s | worst-case image |

**Conclusion — gates are NOT the hotspot.** ~2 s/pass (≤~6 s with 2 corrections) per Sub-Skill is cheap
vs. the sandbox VM stage (minutes, 1–2 cores) and the LLM stages (minutes). Measurement **rules gates
out** and reinforces the candidate targets (not yet measured): **sandbox VM runs (P-2), Cognee double-embedding (P-1, weak), and
RAM/swap (P-4/P-2)**. On this RAM-tight box (7.9 GiB free, 4.8 GiB already swapped), RAM is the binding
constraint, so a 4-wide build would swap-thrash before it ran out of the 16 cores. `test_loaders_perf.py`
is opt-in (`SBAM_PERF=1`), not yet run. Sandbox-VM + full-build + Cognee numbers still need a bigger box
or the perf VM.

## 6. Optimization directions (all preserve retries/accuracy; ranked)

> Not approved. Items 1 and 4 (P-5, P-1) are weak per BK1-BK5; none of these is backed by a measurement yet.

1. **Sandbox verdict cache** keyed on input hashes (P-5) — delete identical re-runs in the correction/
   rebuild loop. Biggest free win.
2. **Global sandbox concurrency budget sized to cores** (P-2) — on CPU-bound work, matching
   concurrency to cores *raises* throughput and *cuts* spurious retries. Not throttling.
3. **Bound worker `max_concurrent_activities` + make the 16-thread pool env-configurable** (P-3).
4. **Cognee single-pass / shared-chunk embedding** (P-1) — avoid the double pass; large CPU+cost cut.
5. **`web` production build / right-size ClamAV** (P-4).
6. **Warm sandbox VM pool** — amortize the ~5-min boot grace.

All of the above are orchestration-level and language-agnostic. **Hot files** touched
(`server/workers/**`, D3-owned) go through proper issues + D3 review.

## 7. Open / uncertain

- This machine's specs (nproc/RAM/Docker) — Tester sheet T3 outstanding (worker stalled; chasing).
- Whether `make runtime-registry` builds on this host (needed for the sandbox-local profile).
- What the mock provider returns and whether any build stage runs end-to-end on it.
- Cognee's vector/graph backends and real embedding cost (perf-VM).
