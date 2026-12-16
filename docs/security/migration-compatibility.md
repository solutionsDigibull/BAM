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

## Reconciliation with upstream `dev` (2026-12-15): head `0123_super_admin_grants`

`origin/dev` is 0 commits ahead of the integration branch (nothing left to pull in); the integration branch is 673 commits ahead of it. The head is a single head (`python -m sbam_api.db.migrate heads`).

Chain after `0115` (ids as they exist in `server/api/sbam_api/migrations/versions/`):

| id | down | note |
|---|---|---|
| 0117_job_recovery_reconciler | 0115_job_recovery_system_scopes | RED-approved reconciler |
| 0119_project_domain_tags | 0117 | |
| 0120_tenant_email_policy | 0119 | RED packet P1 |
| 0121_notification_outbox_claim | 0120 | adds `claimed_at` |
| 0122_merge_dev_reconciliation | 0121 **and** 0108_knowledge_verification | no schema change; joins two heads |
| 0123_super_admin_grants | 0122 | ADR 0049 allow-list table, starts empty |

- **Gaps are intended.** `0116` (finance) and `0118` (masters-scan `temporal_runs.project_id`) do not exist on this branch: both are unmerged RED candidates. Do not create files under those numbers; a later RED revision must chain from the then-current head, never from `0115`.
- **Two revisions share the number 0108.** `0108_account_sessions` (local) and `0108_knowledge_verification` (upstream PR #1539) both descend from `0107_code_attempt_manifest_fk`. Upstream's id is kept exactly as it shipped, because another database may already have it applied; renaming it would orphan that history. `0122` is the merge. Never use `alembic merge` to produce another one.
- **Databases already at an earlier point.** A database at upstream `0108_knowledge_verification` runs every revision it lacks (`0108_account_sessions` .. `0121`, then `0122` and `0123`). No such upgrade was rehearsed for this document (see Verification status). A database at `0121` upgrades through `0122` (no-op) and `0123`. A database already at `0123` is a no-op.
- **0123 on a database without the `sbam_app` role** skips the REVOKE with a warning (as `0069` does); on a compose or deployed stack the role exists and is limited to SELECT.
- **Post-upgrade step (manual, not automatic):** `super_admin_grants` is empty after `0123`, so every super-admin request is refused (fail closed). Add the first operator by SQL as the schema owner, following `docs/runbooks/tenant-and-super-admin-bootstrap.md`. No subject is hardcoded.
- **Verification status.** The earlier three-way schema equality check (fresh vs upstream-then-ours vs previous local baseline) was run at `0115`. For `0117`..`0123` the PG security gate passes on a fresh migration to head (1060 of 1061, §3 of `docs/RELEASE-2026-12-15.md`). A rehearsed upgrade of a populated database from `0115` to `0123` is **unverified** unless the reviewer records one.
- **Rollback.** Each revision has a `downgrade()`, but the deploy tooling never runs one (`docs/runbooks/deploy.md`). Rolling back means redeploying the previous images against the newer schema; whether the previous images tolerate every column added since `0115` was not checked for this document.
