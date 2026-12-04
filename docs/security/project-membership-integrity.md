# Project membership integrity (DB02, #1420)

A membership must share its tenant with both its project and user. Parent UUID primary keys,
scalar foreign keys, their CASCADE actions, and unique(project_id,user_id) remain. Composite
UNIQUE(tenant_id,id) keys and validated membership foreign keys independently enforce that
relationship for direct SQL inserts/updates. This does not prove authorization, active status,
project assignment or session assurance; existing API scoping and404 behavior still apply.

The PostgreSQL migration uses one small-table transaction. It acquires all three tables with
ACCESS EXCLUSIVE NOWAIT and applies local1s lock/30s statement timeouts. A busy table or historical
scope mismatch refuses the upgrade and rolls back; records are never automatically reassigned
or deleted. Successful completion restores earlier timeout settings for subsequent revisions.
Large/busy installations need an approved maintenance window; no concurrent-index fallback is
hidden in this revision. Generate future revisions from the fresh single head; merge dev rather
than rebasing pushed branches.

Downgrade removes only the two composite foreign keys and their parent unique keys. Existing
scalar keys and rows remain. A later dependency must be downgraded first; no CASCADE removal.
Downgrade removes independent tenant consistency enforcement and is not a security-equivalent
rollback. Fence affected writes if that guarantee must remain continuous.

## Reproduce on a disposable PostgreSQL

Use SCHEMA_CHECK_TEST_DSN for a dedicated scratch PostgreSQL, never a production/demo DSN or an
application secret. The scratch connection must be able to create databases and roles. Tests create
and finally drop randomly named db02 databases and a restricted NOLOGIN role; they do not require
the cluster-global sbam_app role. Keep credentials out of shared logs.
From server/, with the project's prepared dependency runtime:

```sh
uv run pytest tests/unit/test_project_membership_integrity.py tests/unit/test_project_membership_integrity_postgres.py tests/unit/test_migrations_import.py -q
uv run pytest tests/api/test_projects.py tests/api/test_rbac.py -q
```

The PostgreSQL module skips when no scratch DSN is configured; a skip is not migration acceptance.
It covers migrated FK checks with a restricted runtime role, scalar/composite cascade coexistence,
duplicate and parent-delete lock barriers, historical mismatch refusal, bounded lock refusal,
fresh upgrade and additive downgrade. SQLite checks metadata compatibility; it cannot prove
PostgreSQL locking or role isolation. Full make check and current-head canonical CI remain gates.

Before any server rollout: inventory actual column types/nullability, existing constraints and
mismatches under approved read-only visibility; retain backup/restore evidence; reserve an idle
write window; verify exact migration source/head, roles and timeouts. Do not print private rows
in general logs. Obtain schema-owner review and explicit live-DDL authorization. No live execution,
RLS activation, identity store, tenant placement, billing or destructive cleanup follows from
merging this integrity change.
