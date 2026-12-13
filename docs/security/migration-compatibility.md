# Migration history compatibility

Upstream `dev` (origin, `1d130f9`) ends at `0107_code_attempt_manifest_fk` (down `0106_job_run_authority`). Published revision ids are never renamed. Local revisions chain after it:

| id | was |
|---|---|
| 0107_code_attempt_manifest_fk | restored to the upstream id/parent (had been renumbered 0113) |
| 0108_account_sessions | 0107_account_sessions |
| 0109_platform_operations | 0108_… |
| 0110_email_account_approval | 0109_… |
| 0111_job_grant_tenant_scope | 0110_… |
| 0112_assistant_thread_lineage | 0111_… |
| 0113_embedding_cache_scope | 0112_… |
| 0114_job_run_lineage, 0115_job_recovery_system_scopes | unchanged (head stays 0115; 0116 finance, 0117 reconciler reservations unchanged) |

Verified on PostgreSQL 16 (scratch containers, nothing live touched): (1) fresh install to head; (2) upstream dev migrated to its head, then our `upgrade head`; (3) a database built by the previous local baseline at 0115, then our `upgrade head` (no-op). The three schemas are identical (`pg_dump -s` diff).

Not supported without a manual step: a database stamped at a *previous local* id in 0107..0113 (`0107_account_sessions` … `0112_embedding_cache_scope`, `0113_code_attempt_manifest_fk`). Those existed only in disposable local fixtures/stacks (recreate them). If one exists, re-point it by `alembic stamp` only after comparing its schema to the target (never blindly). No stamping or history rewrite is performed by the product.
