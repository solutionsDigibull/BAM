"""The legacy runtime role may not DELETE users, tenants or projects (audit R11).

Nothing in the product hard-deletes these rows (they are deactivated or soft-deleted through
`deleted_at`), yet migration 0068 gave `sbam_app` DELETE on every table, so a compromised API could
wipe them. The restricted tenant principals never had it (exposure_specs.HARD_DELETE). The revoke is
conditional because `sbam_app` is optional (see 0087-0089); it creates nothing.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0102_revoke_core_delete"
down_revision: str | Sequence[str] | None = "0101_audit_platform_idempotency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = "sbam.users, sbam.tenants, sbam.projects"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(f"""DO $$ BEGIN
          IF to_regrole('sbam_app') IS NOT NULL THEN
            EXECUTE 'REVOKE DELETE ON {TABLES} FROM sbam_app';
          END IF;
        END $$""")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(f"""DO $$ BEGIN
          IF to_regrole('sbam_app') IS NOT NULL THEN
            EXECUTE 'GRANT DELETE ON {TABLES} TO sbam_app';
          END IF;
        END $$""")
