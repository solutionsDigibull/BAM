"""Platform operations journal: the idempotency/audit record of a platform-admin write.

Super-admin (platform, no tenant) writes of PLATFORM data (the 43 Filetype rows today) run in
reviewed `bam_platform` routines on the operator-session LOGIN (`db/platform_admin_sql.py`). Each routine
writes one `platform_operations` row in the same transaction as the data and its audit: the unique
(principal, kind, request key) makes a retried request a no-op that answers the recorded result, and the
intent fingerprint refuses a reused key for a different request. Only the platform owner touches the table.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0109_platform_operations"
down_revision: str | Sequence[str] | None = "0108_account_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "platform_operations",
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column("principal_id", sa.Uuid(), nullable=False),
        sa.Column("operation_kind", sa.String(length=40), nullable=False),
        sa.Column("request_key", sa.String(length=128), nullable=False),
        sa.Column("intent_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("result", postgresql.JSONB(), nullable=False),
        sa.Column("audit_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["principal_id"], ["sbam.global_principals.principal_id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["audit_id"],
            ["sbam.audit_log.id"],
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.PrimaryKeyConstraint("operation_id", name="pk_platform_operations"),
        sa.UniqueConstraint(
            "principal_id", "operation_kind", "request_key", name="uq_platform_operations_key"
        ),
        schema="sbam",
    )


def downgrade() -> None:
    op.drop_table("platform_operations", schema="sbam")
