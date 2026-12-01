"""assistant_threads: the FDE's assistant chat per user and project, for every device

Revision ID: 0076_assistant_threads
Revises: 0075_knowledge_cancel_request
Create Date: 2026-12-01

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

The thread used to live only in the browser's sessionStorage, so the same account on another
device saw an empty chat. Nothing is backfilled: browsers upload their copy on the next save.
sbam_app gets its privileges from the default privileges set in 0068.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0076_assistant_threads"
down_revision: str | Sequence[str] | None = "0075_knowledge_cancel_request"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "assistant_threads",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "messages", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False
        ),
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
            "row_version >= 1", name=op.f("ck_assistant_threads_row_version_positive")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assistant_threads")),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "user_id",
            name=op.f("uq_assistant_threads_tenant_id_project_id_user_id"),
        ),
        schema="sbam",
    )
    for column in ("tenant_id", "project_id"):
        op.create_index(
            op.f(f"ix_assistant_threads_{column}"), "assistant_threads", [column], schema="sbam"
        )


def downgrade() -> None:
    for column in ("project_id", "tenant_id"):
        op.drop_index(
            op.f(f"ix_assistant_threads_{column}"), table_name="assistant_threads", schema="sbam"
        )
    op.drop_table("assistant_threads", schema="sbam")
