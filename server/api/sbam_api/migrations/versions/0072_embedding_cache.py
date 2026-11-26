"""embedding_cache: one text's embedding vector per tenant, model and size (#1016, ADR 0046)

Revision ID: 0072_embedding_cache
Revises: 0071_llm_budget_reservations
Create Date: 2026-11-25

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

Relevance by embedding and SOW ranking embed the same chunk text; this keeps each vector once.
UNIQUE(tenant_id, text_sha256, model, dims): nothing crosses tenants and models never mix. The
vector is float32 little-endian in bytea (no pgvector: similarity is computed in Python).
sbam_app gets its privileges from the default privileges set in 0068.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0072_embedding_cache"
down_revision: str | Sequence[str] | None = "0071_llm_budget_reservations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "embedding_cache",
        sa.Column("text_sha256", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=200), nullable=False),
        sa.Column("dims", sa.Integer(), nullable=False),
        sa.Column("vector", sa.LargeBinary(), nullable=False),
        sa.Column("document_version_id", sa.Uuid(), nullable=True),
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
            "row_version >= 1", name=op.f("ck_embedding_cache_row_version_positive")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_embedding_cache")),
        sa.UniqueConstraint(
            "tenant_id",
            "text_sha256",
            "model",
            "dims",
            name=op.f("uq_embedding_cache_tenant_id_text_sha256_model_dims"),
        ),
        schema="sbam",
    )
    for name, columns in (
        ("ix_embedding_cache_tenant_id", ["tenant_id"]),
        ("ix_embedding_cache_document_version_id", ["document_version_id"]),
    ):
        op.create_index(op.f(name), "embedding_cache", columns, schema="sbam")


def downgrade() -> None:
    for name in ("ix_embedding_cache_document_version_id", "ix_embedding_cache_tenant_id"):
        op.drop_index(op.f(name), table_name="embedding_cache", schema="sbam")
    op.drop_table("embedding_cache", schema="sbam")
