# RLS overhead and principal scaling, final head (measured 2026-12-08)

Source: `docs/perf/rls-bench-final.json`, produced by `server/scripts/perf/rls_overhead_bench.py
--represented 10 100 1000 3000 10000 --repeats 3 --iterations 300` against the isolated owned fixture
(`scripts/ci/pg_security_fixture.sh`, PostgreSQL 16.15, 1 GiB, 3 CPUs, `fsync=off`), principals
provisioned through the real fixed-login provisioning with shared runtime groups. 4 active tenants,
2,000 rows each, 1,200 samples per repeat. A shared, loaded development host: compare columns within
a row, and the trend across rows, not absolute values.

See the table below (generated from the JSON). The design guarantees are unchanged: fixed per-tenant
LOGINs, FORCEd restrictive barrier, no per-principal table grants (ACLs stay at <= 8 entries).

| Represented principals | RLS-scoped query p50 / p95 (ms) | Control without RLS p50 / p95 (ms) | Buffer hits (plan) |
|---:|---:|---:|---:|
| 10 | 1.48 / 1.55 | 0.41 / 0.47 | 66 |
| 100 | 1.60 / 1.70 | 0.41 / 0.45 | 78 |
| 1,000 | 1.59 / 1.69 | 0.42 / 0.44 | 96 |
| 3,000 | 1.61 / 1.71 | 0.41 / 0.47 | 92 |
| 10,000 | 1.58 / 1.70 | 0.41 / 0.47 | 94 |

## Reading it

- **Flat in the number of principals**: 1.48 -> 1.58 ms p50 over three orders of magnitude (+7%). The
  design before the fix read 16,320 buffers and took 7.82 ms p50 at 1,000 principals; the indexed
  `tenant_binding()` probe and shared runtime groups removed that growth. Buffer hits stay under 100.
- **ACL growth**: tables carry at most 8 ACL entries regardless of principal count (grants live on the
  per-purpose groups, not on each login).
- **Residual cost, stated honestly**: about 1.1 ms per statement over an RLS-free control. It is the
  two `tenant_binding()` evaluations the policy performs per statement. Merging them into one
  evaluation is a policy change that needs the database owner's review; it is NOT done here.
- **Connection pooling and contention**: the principal pool manager bounds sockets per process
  (`db_routing_connection_budget`, default 8 for workers, 24 for the API, hard cap 32) and per
  principal (`db_routing_pool_size`); `tests/unit/test_principal_scaling_postgres.py` and
  `test_db_routing_on_postgres.py` cover bounded budgets and contention under the gate.
- Provisioning of 10,000 principals completes in minutes on this fixture (earlier measurement ~2 min);
  the limit is the pool budget, not provisioning.
