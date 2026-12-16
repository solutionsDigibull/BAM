"""super_admin_grants: the allow-list of subjects that may use super-admin routes (ADR 0049)

Revision ID: 0123_super_admin_grants
Revises: 0122_merge_dev_reconciliation
Create Date: 2026-12-15

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev;
touch only your module's tables; downgrade() undoes exactly this revision and nothing older.
Renumbered 0118 -> 0122 -> 0123 at merge time (0121_notification_outbox_claim, then
0122_merge_dev_reconciliation, each merged into integration first and took the head); content
is unchanged.

The table starts EMPTY: with no row, every super-admin is refused (fail closed). The first operator
is added with direct database access, following the runbook; no subject is hardcoded here. The
runtime role `sbam_app` (0068) can only SELECT: the API cannot add a row for itself. Without the
role (a scratch database outside the compose stack) the REVOKE is skipped with a warning, as 0069
does.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

log = logging.getLogger("alembic.runtime.migration")

revision: str = "0123_super_admin_grants"
down_revision: str | Sequence[str] | None = "0122_merge_dev_reconciliation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _applies() -> bool:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return False
    if not bind.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname = 'sbam_app'").first():
        log.warning(
            "role sbam_app does not exist: no privileges revoked on super_admin_grants. Run "
            "compose/postgres/roles.sh and migrate again (ADR 0049)"
        )
        return False
    return True


def upgrade() -> None:
    op.create_table(
        "super_admin_grants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("keycloak_sub", sa.String(length=64), nullable=False),
        sa.Column("granted_by", sa.String(length=255), nullable=False),
        sa.Column("note", sa.String(length=255), nullable=True),
        sa.Column(
            "granted_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_super_admin_grants")),
        sa.UniqueConstraint("keycloak_sub", name=op.f("uq_super_admin_grants_keycloak_sub")),
        schema="sbam",
    )
    if _applies():
        op.execute("REVOKE INSERT, UPDATE, DELETE ON sbam.super_admin_grants FROM sbam_app")


def downgrade() -> None:
    op.drop_table("super_admin_grants", schema="sbam")
