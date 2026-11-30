"""tenant_system_settings: the admin System Settings table, one row per tenant (#1235)

Revision ID: 0074_tenant_system_settings
Revises: 0073_upload_reservation_path
Create Date: 2026-11-27

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

A tenant without a row reads the wireframe's 8 default rows, so nothing is seeded. sbam_app gets
its privileges from the default privileges set in 0068.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0074_tenant_system_settings"
down_revision: str | Sequence[str] | None = "0073_upload_reservation_path"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tenant_system_settings",
        sa.Column("rows", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("created_by", sa.String(length=255), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "row_version >= 1", name=op.f("ck_tenant_system_settings_row_version_positive")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tenant_system_settings")),
        sa.UniqueConstraint("tenant_id", name=op.f("uq_tenant_system_settings_tenant_id")),
        schema="sbam",
    )
    op.create_index(
        op.f("ix_tenant_system_settings_tenant_id"),
        "tenant_system_settings",
        ["tenant_id"],
        schema="sbam",
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_tenant_system_settings_tenant_id"),
        table_name="tenant_system_settings",
        schema="sbam",
    )
    op.drop_table("tenant_system_settings", schema="sbam")
