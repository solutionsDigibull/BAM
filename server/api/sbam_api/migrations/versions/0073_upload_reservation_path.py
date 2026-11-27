"""upload_reservations: the file's path inside the folder the FDE picked (#1217)

Revision ID: 0073_upload_reservation_path
Revises: 0072_embedding_cache
Create Date: 2026-11-27

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

A folder upload announces each file's relative path; the reservation keeps it until the upload
finishes, when it becomes the document's `archive_path`. Display text only, never a storage key.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0073_upload_reservation_path"
down_revision: str | Sequence[str] | None = "0072_embedding_cache"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "upload_reservations",
        sa.Column("relative_path", sa.String(length=1024), nullable=True),
        schema="sbam",
    )


def downgrade() -> None:
    op.drop_column("upload_reservations", "relative_path", schema="sbam")
