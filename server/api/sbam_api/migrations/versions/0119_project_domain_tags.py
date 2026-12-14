# ruff: noqa: E501
"""projects: domain_tags

Revision ID: 0119_project_domain_tags
Revises: 0117_job_recovery_reconciler
Create Date: 2026-12-15

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

AMBER, additive: a project's domain tags ("Education", "CRM") pick which slice of the platform masters
catalog its snapshot pins (untagged and General entries always). Empty (the default) keeps the whole
catalog, so existing projects are unchanged. New column on the already tenant-scoped `projects` table:
it inherits that table's RLS and ownership, no new policy or grant.

NUMBER IS PROVISIONAL: assign the real next number (and down_revision) at merge time.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0119_project_domain_tags"
down_revision: str | Sequence[str] | None = "0117_job_recovery_reconciler"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column(
            "domain_tags",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        schema="sbam",
    )


def downgrade() -> None:
    op.drop_column("projects", "domain_tags", schema="sbam")
