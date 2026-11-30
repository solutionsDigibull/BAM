"""email_outbox and invitations: the SMTP outbox and BAM-owned account invitations (ADR 0048, #1261)

Revision ID: 0076_email_outbox_invitations
Revises: 0075_knowledge_cancel_request
Create Date: 2026-11-28

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

Two new tenant-owned tables for the provider-independent SMTP + provisioning epic:
  * email_outbox: one row per message the API enqueues and the worker dispatcher drains. `context`
    and `rendered_body` are nulled on SENT/DEAD; `idempotency_key` is unique per tenant.
  * invitations: one row per invitation; only the token's SHA-256 hash is stored (`token_hash`,
    globally unique). One live (PENDING) invitation per address per tenant is enforced here by the
    partial unique index `uq_invitations_tenant_id_email_pending` (F-003, #1277); a re-invite after
    expiry, revocation or acceptance is still allowed.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0076_email_outbox_invitations"
down_revision: str | Sequence[str] | None = "0075_knowledge_cancel_request"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "email_outbox",
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("to_email", sa.String(length=254), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("template", sa.String(length=128), nullable=False),
        sa.Column("context", sa.JSON(), nullable=True),
        sa.Column("rendered_body", sa.Text(), nullable=True),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("idempotency_key", sa.String(length=255), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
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
        sa.CheckConstraint("kind IN ('INVITATION')", name=op.f("ck_email_outbox_kind_valid")),
        sa.CheckConstraint(
            "state IN ('PENDING', 'SENDING', 'SENT', 'FAILED', 'DEAD')",
            name=op.f("ck_email_outbox_state_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_email_outbox")),
        schema="sbam",
    )
    op.create_index(
        "ix_email_outbox_state_next_attempt_at",
        "email_outbox",
        ["state", "next_attempt_at"],
        unique=False,
        schema="sbam",
    )
    op.create_index(
        op.f("ix_email_outbox_tenant_id"),
        "email_outbox",
        ["tenant_id"],
        unique=False,
        schema="sbam",
    )
    op.create_index(
        "uq_email_outbox_tenant_id_idempotency_key",
        "email_outbox",
        ["tenant_id", "idempotency_key"],
        unique=True,
        schema="sbam",
    )
    op.create_table(
        "invitations",
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column(
            "roles",
            postgresql.ARRAY(sa.String(length=40)).with_variant(sa.JSON(), "sqlite"),
            nullable=False,
        ),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resend_count", sa.Integer(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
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
            "state IN ('PENDING', 'ACCEPTED', 'EXPIRED', 'REVOKED')",
            name=op.f("ck_invitations_state_valid"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invitations")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_invitations_token_hash")),
        schema="sbam",
    )
    op.create_index(
        op.f("ix_invitations_tenant_id"), "invitations", ["tenant_id"], unique=False, schema="sbam"
    )
    op.create_index(
        "ix_invitations_tenant_id_email",
        "invitations",
        ["tenant_id", "email"],
        unique=False,
        schema="sbam",
    )
    op.create_index(
        "ix_invitations_tenant_id_state",
        "invitations",
        ["tenant_id", "state"],
        unique=False,
        schema="sbam",
    )
    op.create_index(
        "uq_invitations_tenant_id_email_pending",
        "invitations",
        ["tenant_id", "email"],
        unique=True,
        schema="sbam",
        postgresql_where=sa.text("state = 'PENDING'"),
    )


def downgrade() -> None:
    op.drop_index("uq_invitations_tenant_id_email_pending", table_name="invitations", schema="sbam")
    op.drop_index("ix_invitations_tenant_id_state", table_name="invitations", schema="sbam")
    op.drop_index("ix_invitations_tenant_id_email", table_name="invitations", schema="sbam")
    op.drop_index(op.f("ix_invitations_tenant_id"), table_name="invitations", schema="sbam")
    op.drop_table("invitations", schema="sbam")
    op.drop_index(
        "uq_email_outbox_tenant_id_idempotency_key", table_name="email_outbox", schema="sbam"
    )
    op.drop_index(op.f("ix_email_outbox_tenant_id"), table_name="email_outbox", schema="sbam")
    op.drop_index("ix_email_outbox_state_next_attempt_at", table_name="email_outbox", schema="sbam")
    op.drop_table("email_outbox", schema="sbam")
