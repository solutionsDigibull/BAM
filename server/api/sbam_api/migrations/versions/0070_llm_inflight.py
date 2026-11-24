"""llm_inflight: the lease on a cache key while one caller asks the model

Revision ID: 0070_llm_inflight
Revises: 0069_audit_log_immutable
Create Date: 2026-11-24

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

#419: concurrent identical LLM calls claim the key here (UNIQUE(tenant_id, cache_key) picks one
winner); the others wait for its answer in `llm_derivatives`. sbam_app gets its privileges from the
default privileges set in 0068.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0070_llm_inflight"
down_revision: str | Sequence[str] | None = "0069_audit_log_immutable"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "llm_inflight",
        sa.Column("cache_key", sa.String(length=64), nullable=False),
        sa.Column("owner", sa.String(length=255), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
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
        sa.CheckConstraint("row_version >= 1", name=op.f("ck_llm_inflight_row_version_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_llm_inflight")),
        sa.UniqueConstraint(
            "tenant_id", "cache_key", name=op.f("uq_llm_inflight_tenant_id_cache_key")
        ),
        schema="sbam",
    )
    op.create_index(op.f("ix_llm_inflight_tenant_id"), "llm_inflight", ["tenant_id"], schema="sbam")


def downgrade() -> None:
    op.drop_index(op.f("ix_llm_inflight_tenant_id"), table_name="llm_inflight", schema="sbam")
    op.drop_table("llm_inflight", schema="sbam")
