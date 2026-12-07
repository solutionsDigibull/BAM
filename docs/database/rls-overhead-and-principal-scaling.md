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

## Root cause (reproduced, then fixed)

On a kept 1,000-principal database each statement of `tenant_binding()` was run alone with buffer counts:
the registry lookup costs **5 buffers**; `NOT EXISTS (SELECT 1 FROM pg_class WHERE relowner = …)` is a **sequential
scan of pg_class: 15,635 hit + 656 read = the ~16,300 measured**. `pg_class` held only 1,135 rows but **16,288 pages**,
because 58 tables each carried a **1,001-entry ACL** (one per principal). Two defects compounded:
(1) ownership probes with no index (pg_class, pg_proc, pg_namespace), (2) ACLs that grow with the principal count,
which inflates exactly the catalogue those probes scan, and which finally overflows the catalogue row at ~3,000.

## Fix (implemented, `claude/integration-local`)

* **Shared NOLOGIN runtime groups** `bam_rt_read|job|command|private` hold the reviewed table privileges **once**
  (`tenancy/runtime_groups.py`). A tenant LOGIN gets one `INHERIT TRUE, SET FALSE` membership: privileges flow,
  but `SET ROLE` is impossible, so `session_user = current_user` stays the individual, immutable tenant identity.
* `bam_guard.tenant_binding()` looks the binding up by the UNIQUE `role_name` index and checks ownership with one
  indexed `pg_shdepend` probe instead of scanning three catalogues. The same probe replaces the scans in the
  per-connection session check and in `register_principal`.
* `bam_guard.runtime_membership_ok()` (re-evaluated on **every** binding lookup) allows a login at most ONE membership: its
  own purpose's group, which must be inert: no LOGIN, no elevated attribute, owns nothing, member of nothing, and the
  membership must be inherit-only. Wrong group, a second group, a group gaining LOGIN/BYPASSRLS, a login owning an
  object, or a SET-capable membership all make the binding return nothing (tested).
* `convert_logins_to_groups()` converts an environment built the old way, idempotently, without changing any
  tenant's effective access (tested).
* No universal login, no caller-controlled tenant, no BYPASSRLS role, no change to the barrier policies.

## Measured after (same script, same host, `docs/perf/2026-12-07-rls-bench-after-*.json`)

Represented tenants vs one statement through the barrier (A = fixed LOGIN, no predicate; C = owner baseline):

| represented principals | A p50 | A p95 (median of repeats) | C p50 | buffers per `tenant_binding()` |
|---|---|---|---|---|
| 10 | 1.49 ms | 1.66 ms | 0.40 ms | 41 |
| 100 | 1.52 ms | 1.65 ms | 0.40 ms | 41 |
| 1,000 | 1.59 ms (was **7.82**) | 1.78 ms (was 8.52) | 0.39 ms | 41 (was **16,320**) |
| 3,000 | 1.57 ms | 1.77 ms | 0.40 ms | n/a (provisioning failed before) |
| 10,000 | 1.51 ms | 1.58 ms | 0.40 ms | n/a (impossible before) |

* The barrier overhead is **flat** from 10 to 10,000 principals (about 1.1 ms over the owner baseline), a 4.9x
  reduction at 1,000 and a removed scaling cliff.
* Provisioning: 1,000 principals incl. the whole benchmark now take ~41 s (was 187 s); **10,000 principals
  provision in ~2 minutes** where 2,000 did not finish in 800 s and 3,000 failed. Every table ACL has <= 8 entries
  at any N (asserted at N=300 in `tests/unit/test_principal_scaling_postgres.py`).
* **Remaining cost, not removed:** ~1.1 ms per statement is two `tenant_binding()` evaluations (scope policy and
  identity policy are separate `InitPlan`s, ~0.55 ms each: a plpgsql VOLATILE call plus the `FOR SHARE`
  credential guard). Halving it means merging the two policies, a barrier-design change left to the DB owner and
  security review.
* Not measured here: concurrent users and connection storms. The figures are one connection per principal, 4
  active principals, 2,000 rows each; they are NOT capacity claims.
