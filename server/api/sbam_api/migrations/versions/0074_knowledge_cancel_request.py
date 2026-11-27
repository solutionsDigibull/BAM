"""knowledge_versions: the FDE's request to stop a running build (#1199)

Revision ID: 0074_knowledge_cancel_request
Revises: 0073_upload_reservation_path
Create Date: 2026-11-27

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

`POST P/knowledge/{kv_id}/cancel` sets both on a BUILDING version; the build's heartbeat sees the
request and ends it as FAILED `KnowledgeBuildCancelled`. Set once: a second cancel changes nothing.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0074_knowledge_cancel_request"
down_revision: str | Sequence[str] | None = "0073_upload_reservation_path"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "knowledge_versions",
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        schema="sbam",
    )
    op.add_column(
        "knowledge_versions",
        sa.Column("cancel_requested_by", sa.String(length=255), nullable=True),
        schema="sbam",
    )


def downgrade() -> None:
    op.drop_column("knowledge_versions", "cancel_requested_by", schema="sbam")
    op.drop_column("knowledge_versions", "cancel_requested_at", schema="sbam")
