"""Index the operation-bound login gate (#1386)

Revision ID: 0082_invitation_subject_lookup
Revises: 0081_rule_settings
Create Date: 2026-12-04 00:05:00.827143

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0082_invitation_subject_lookup"
down_revision: str | Sequence[str] | None = "0081_rule_settings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_identity_provisioning_invitation_subject",
        "identity_provisioning_operations",
        ["tenant_id", "idp_subject"],
        schema="sbam",
        postgresql_where=sa.text("source_kind = 'INVITATION'"),
        sqlite_where=sa.text("source_kind = 'INVITATION'"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_identity_provisioning_invitation_subject",
        table_name="identity_provisioning_operations",
        schema="sbam",
    )
