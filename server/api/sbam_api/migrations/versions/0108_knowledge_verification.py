"""knowledge_versions.verification: the Verify questions and answers of a version (#1487)

Revision ID: 0108_knowledge_verification
Revises: 0107_code_attempt_manifest_fk
Create Date: 2026-12-14

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

A nullable JSON column (KnowledgeVerification): existing rows keep NULL (no questions asked yet),
so the migration rewrites no data.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0108_knowledge_verification"
down_revision: str | Sequence[str] | None = "0107_code_attempt_manifest_fk"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "knowledge_versions",
        sa.Column("verification", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        schema="sbam",
    )


def downgrade() -> None:
    op.drop_column("knowledge_versions", "verification", schema="sbam")
