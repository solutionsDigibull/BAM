"""sow_versions.verification: what a SOW generation could not check (DF-30, #1431)

Revision ID: 0084_sow_verification
Revises: 0083_project_member_scope
Create Date: 2026-12-04

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

A nullable JSON column: existing rows keep NULL (nothing is known about their checks), so the
migration rewrites no data.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0084_sow_verification"
down_revision: str | Sequence[str] | None = "0083_project_member_scope"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sow_versions",
        sa.Column("verification", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        schema="sbam",
    )


def downgrade() -> None:
    op.drop_column("sow_versions", "verification", schema="sbam")
