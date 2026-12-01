"""tenant_licenses: the admin License & Payments table, one row per tenant (#1246)

Revision ID: 0078_tenant_licenses
Revises: 0077_email_outbox_invitations
Create Date: 2026-11-27

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

A tenant without a row reads the wireframe's 5 default rows, so nothing is seeded. sbam_app gets
its privileges from the default privileges set in 0068.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0078_tenant_licenses"
down_revision: str | Sequence[str] | None = "0077_email_outbox_invitations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tenant_licenses",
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
            "row_version >= 1", name=op.f("ck_tenant_licenses_row_version_positive")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tenant_licenses")),
        sa.UniqueConstraint("tenant_id", name=op.f("uq_tenant_licenses_tenant_id")),
        schema="sbam",
    )
    op.create_index(
        op.f("ix_tenant_licenses_tenant_id"),
        "tenant_licenses",
        ["tenant_id"],
        schema="sbam",
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_tenant_licenses_tenant_id"),
        table_name="tenant_licenses",
        schema="sbam",
    )
    op.drop_table("tenant_licenses", schema="sbam")
