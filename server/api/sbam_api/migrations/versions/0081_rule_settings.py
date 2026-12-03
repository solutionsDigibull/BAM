"""rule_settings: the tenant's Rules workspace documents (#1353)

Revision ID: 0081_rule_settings
Revises: 0080_provisioning_checkpoint
Create Date: 2026-12-03

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

RBAC matrix, guardrails, guardrail lists and costing tables: one JSON document per (tenant, key),
replaced as a whole by `PUT /admin/rule-settings/{key}`. Tenant-level today (`project_id` NULL);
the nullable `project_id` and its partial unique index let a project override be added later
without a migration that rewrites data.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0081_rule_settings"
down_revision: str | Sequence[str] | None = "0080_provisioning_checkpoint"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KEYS = "'rbac_matrix', 'guardrails', 'guardrail_lists', 'costing_tables'"


def upgrade() -> None:
    op.create_table(
        "rule_settings",
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("key", sa.String(length=32), nullable=False),
        sa.Column("doc", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
        sa.CheckConstraint("row_version >= 1", name=op.f("ck_rule_settings_row_version_positive")),
        sa.CheckConstraint(f"key IN ({_KEYS})", name=op.f("ck_rule_settings_key_valid")),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["sbam.projects.id"],
            name=op.f("fk_rule_settings_project_id_projects"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rule_settings")),
        schema="sbam",
    )
    op.create_index(
        op.f("ix_rule_settings_tenant_id"), "rule_settings", ["tenant_id"], schema="sbam"
    )
    op.create_index(
        op.f("ix_rule_settings_project_id"), "rule_settings", ["project_id"], schema="sbam"
    )
    op.create_index(
        "uq_rule_settings_tenant_key",
        "rule_settings",
        ["tenant_id", "key"],
        unique=True,
        schema="sbam",
        postgresql_where=sa.text("project_id IS NULL"),
    )
    op.create_index(
        "uq_rule_settings_project_key",
        "rule_settings",
        ["tenant_id", "project_id", "key"],
        unique=True,
        schema="sbam",
        postgresql_where=sa.text("project_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_rule_settings_project_key", table_name="rule_settings", schema="sbam")
    op.drop_index("uq_rule_settings_tenant_key", table_name="rule_settings", schema="sbam")
    op.drop_index(op.f("ix_rule_settings_project_id"), table_name="rule_settings", schema="sbam")
    op.drop_index(op.f("ix_rule_settings_tenant_id"), table_name="rule_settings", schema="sbam")
    op.drop_table("rule_settings", schema="sbam")
