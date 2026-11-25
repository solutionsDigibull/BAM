"""llm_budget_reservations: estimated cost held against the USD budgets while a call runs

Revision ID: 0071_llm_budget_reservations
Revises: 0070_llm_inflight
Create Date: 2026-11-25

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

#419 PR2: a call reserves its estimated cost (under a per-tenant advisory lock, for milliseconds)
before it runs, so concurrent calls cannot all pass the budget check and overshoot together.
sbam_app gets its privileges from the default privileges set in 0068.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0071_llm_budget_reservations"
down_revision: str | Sequence[str] | None = "0070_llm_inflight"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "llm_budget_reservations",
        sa.Column("temporal_workflow_id", sa.String(length=255), nullable=False),
        sa.Column("owner", sa.String(length=255), nullable=False),
        sa.Column("amount_usd", sa.Numeric(precision=12, scale=6), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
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
            "row_version >= 1", name=op.f("ck_llm_budget_reservations_row_version_positive")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_llm_budget_reservations")),
        schema="sbam",
    )
    for name, columns in (
        ("ix_llm_budget_reservations_tenant_id", ["tenant_id"]),
        ("ix_llm_budget_reservations_project_id", ["project_id"]),
        ("ix_llm_budget_reservations_tenant_id_project_id", ["tenant_id", "project_id"]),
        ("ix_llm_budget_reservations_expires_at", ["expires_at"]),
    ):
        op.create_index(op.f(name), "llm_budget_reservations", columns, schema="sbam")


def downgrade() -> None:
    for name in (
        "ix_llm_budget_reservations_expires_at",
        "ix_llm_budget_reservations_tenant_id_project_id",
        "ix_llm_budget_reservations_project_id",
        "ix_llm_budget_reservations_tenant_id",
    ):
        op.drop_index(op.f(name), table_name="llm_budget_reservations", schema="sbam")
    op.drop_table("llm_budget_reservations", schema="sbam")
