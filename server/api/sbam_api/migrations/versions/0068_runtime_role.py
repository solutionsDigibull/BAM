"""runtime_role

Revision ID: 0068_runtime_role
Revises: 0067_certification_reuse
Create Date: 2026-11-24

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev;
touch only your module's tables; downgrade() undoes exactly this revision and nothing older.

#433 PR1: the API and every worker connect as `sbam_app`, a DML-only role; `sbam` stays the owner
and runs the migrations. This grants `sbam_app` USAGE on schema `sbam`, SELECT/INSERT/UPDATE/DELETE
on its tables, USAGE/SELECT on its sequences, the same on future ones (default privileges of
`sbam`), and leaves `alembic_version` read-only. No TRUNCATE, REFERENCES or TRIGGER: it can't empty
a table, disable a trigger (not the owner) or run DDL. The role itself is created by
compose/postgres/roles.sh (`sbam` has no CREATEROLE), so this fails loudly when it is missing.
Downgrade revokes everything granted here (the role had no privileges on `sbam` before); the role
stays. PR2 revokes UPDATE/DELETE on audit_log.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0068_runtime_role"
down_revision: str | Sequence[str] | None = "0067_certification_reuse"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _role_exists() -> bool:
    return bool(
        op.get_bind().exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname = 'sbam_app'").first()
    )


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    if not _role_exists():
        raise RuntimeError(
            "role sbam_app does not exist: run compose/postgres/roles.sh as the superuser "
            "(the `db-roles` compose service does) before migrating (#433)"
        )
    op.execute("GRANT USAGE ON SCHEMA sbam TO sbam_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA sbam TO sbam_app")
    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA sbam TO sbam_app")
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE sbam IN SCHEMA sbam "
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO sbam_app"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE sbam IN SCHEMA sbam "
        "GRANT USAGE, SELECT ON SEQUENCES TO sbam_app"
    )
    op.execute("REVOKE INSERT, UPDATE, DELETE ON sbam.alembic_version FROM sbam_app")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql" or not _role_exists():
        return  # nothing was granted to a role that is gone
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE sbam IN SCHEMA sbam "
        "REVOKE USAGE, SELECT ON SEQUENCES FROM sbam_app"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE sbam IN SCHEMA sbam "
        "REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM sbam_app"
    )
    op.execute("REVOKE USAGE, SELECT ON ALL SEQUENCES IN SCHEMA sbam FROM sbam_app")
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA sbam FROM sbam_app")
    op.execute("REVOKE USAGE ON SCHEMA sbam FROM sbam_app")
