# Fixed-LOGIN barrier cost and per-principal scaling (M11, measured 2026-12-07)

Script: `server/scripts/perf/rls_overhead_bench.py` (repeatable, owned disposable PostgreSQL 16.15,
1 GB / 3 CPU container, host load average 2.65 on 16 cores at the start). Raw result for 1,000:
`docs/perf/2026-12-07-rls-bench-1000.json`.

## Measured

**1,000 represented tenants, 4 active, 2,000 `projects` rows each, 5 repeats x 4 principals x 300 samples,
connections opened once, warm-up discarded:**

| Mode | What differs | p50 | p95 (median of 5 repeats) | p95 spread |
|---|---|---|---|---|
| A fixed LOGIN, **no** tenant predicate (production shape) | the barrier decides | 7.82 ms | 8.52 ms | 0.61 ms |
| B fixed LOGIN **with** explicit predicate | barrier AND predicate | 7.89 ms | 8.71 ms | 0.35 ms |
| C owner role (bypasses RLS), explicit predicate | audit baseline | 0.39 ms | 0.45 ms | 0.06 ms |

* The barrier costs about **7.4 ms per statement, roughly 20x**, at this scale. A and B are equal, so the cost is
  the barrier itself, **not** the absence of a predicate. Repeats agree within about 0.6 ms: this is not noise.
* `EXPLAIN (ANALYZE, BUFFERS)` of A: two `InitPlan`s call `tenant_binding()`; **each reads about 16,300 buffers**
  (6.05 ms and 3.66 ms of a 10.5 ms plan). The table scan itself was cheap.

**Provisioning, same script:** 1,000 principals provisioned in about 3 minutes. 2,000 did **not finish in 800 s**.
3,000 failed outright: `psycopg.errors.ProgramLimitExceeded: row is too big: size 8168, maximum size 8160` on
`GRANT SELECT ON TABLE sbam.account_approvals TO <login>`.

## What this means (inference, labelled)

1. The audit's "p95 46 ms vs 5 ms at 1,000, gone at 10,000" was **not** shown to be an artifact: with launch time
   removed the penalty reproduces, and it is attributable to a plan node. The audit's 10,000 figure was not reproduced
   here and should not be relied on (provisioning cannot reach that scale as built).
2. About 16 k buffers per call is consistent with `tenant_binding()` reading the whole binding registry
   (one row per principal) instead of one row by login. **Inference, not yet proven**: the function body and its index
   were not changed or instrumented here. If true, cost grows linearly with represented tenants.
3. **Hard ceiling (measured):** granting every principal individually on each table grows that table's ACL until the
   `pg_class` row cannot hold it. Somewhere between 1,000 and 3,000 principals provisioning stops working.
   Provisioning time also grows super-linearly on the way there.

## Not done / recommended (owner: DB team)

* Look up the binding by `session_user` through an index (and cache the scalar once per statement), then re-measure
  with this script. Success criterion: A within about 2x of C and flat as `--represented` grows.
* Grant runtime privileges to a few NOLOGIN group roles per purpose, not to each principal, and keep identity by
  `session_user`; logins join the group. This removes the ACL ceiling. It changes the privilege model, so it needs
  the DB owner's and security review, not an edit here.
* Re-run `--represented 1000 3000 10000` after both changes. No capacity claim about tenant counts is made.
