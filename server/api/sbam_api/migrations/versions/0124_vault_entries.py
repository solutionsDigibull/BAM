"""vault_entries

Revision ID: 0124_vault_entries
Revises: 0123_super_admin_grants
Create Date: 2026-12-17

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

Reversible masking Vault (ADR 0030 companion, ported from the input-eval reference's
`knowledge/masking.py`): one row per masked value of a project. A value is stored only encrypted
(AES-256-GCM, `connections.crypto`): `ciphertext` and `key_id` are always set (never null, unlike
`project_connections` where a value may be absent — a Vault entry only exists once a value was
found and sealed). `value_hash` is a blind HMAC lookup tag (never the plaintext, never reversible
on its own) that gives "the same value always gets the same token" without ever storing or
indexing a plaintext value. Downgrade drops the table and with it every masked value's mapping;
`unmask` on older masked text then stops working, which is the point of a secret store.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0124_vault_entries"
down_revision: str | Sequence[str] | None = "0123_super_admin_grants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEXED = ("project_id", "tenant_id")


def upgrade() -> None:
    op.create_table(
        "vault_entries",
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("token", sa.String(length=48), nullable=False),
        sa.Column("value_hash", sa.String(length=64), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("key_id", sa.String(length=32), nullable=False),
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
            "kind IN ('CONN', 'ENDPOINT', 'EMAIL', 'IP', 'PHONE', 'KEY', 'LOCATION',"
            " 'EMPLOYEESROLES', 'DATASOURCES', 'ASSETS', 'FDENOTES', 'CONFIDENTIAL')",
            name=op.f("ck_vault_entries_kind_valid"),
        ),
        sa.CheckConstraint("row_version >= 1", name=op.f("ck_vault_entries_row_version_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vault_entries")),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "token",
            name=op.f("uq_vault_entries_tenant_id_project_id_token"),
        ),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "value_hash",
            name=op.f("uq_vault_entries_tenant_id_project_id_value_hash"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["sbam.tenants.id"],
            name=op.f("fk_vault_entries_tenant_id_tenants"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["sbam.projects.tenant_id", "sbam.projects.id"],
            name=op.f("fk_vault_entries_tenant_project"),
            ondelete="RESTRICT",
        ),
        schema="sbam",
    )
    for column in INDEXED:
        op.create_index(
            op.f(f"ix_vault_entries_{column}"),
            "vault_entries",
            [column],
            unique=False,
            schema="sbam",
        )


def downgrade() -> None:
    for column in reversed(INDEXED):
        op.drop_index(
            op.f(f"ix_vault_entries_{column}"),
            table_name="vault_entries",
            schema="sbam",
        )
    op.drop_table("vault_entries", schema="sbam")
