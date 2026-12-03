"""Bound approval and durable identity provisioning (#1339).

Revision ID: 0079_account_provisioning
Revises: 0078_tenant_licenses
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0079_account_provisioning"
down_revision: str | Sequence[str] | None = "0078_tenant_licenses"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def common() -> list[sa.Column]:  # type: ignore[type-arg]
    return [
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("created_by", sa.String(255)),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
    ]


def upgrade() -> None:
    op.create_table(
        "account_approvals",
        *common(),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("actor_sub", sa.String(255), nullable=False),
        sa.Column("session_id", sa.String(255), nullable=False),
        sa.Column("approval_email", sa.String(254), nullable=False),
        sa.Column("request_snapshot", sa.JSON(), nullable=False),
        sa.Column("code_digest", sa.String(64), nullable=False),
        sa.Column("key_version", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.CheckConstraint("row_version >= 1", name="row_version_positive"),
        sa.CheckConstraint(
            "state IN ('PENDING','CONSUMED','LOCKED','EXPIRED')", name="state_valid"
        ),
        sa.CheckConstraint("attempts BETWEEN 0 AND 3", name="attempts_range"),
        sa.CheckConstraint("length(code_digest) = 64", name="digest_length"),
        sa.CheckConstraint("length(request_fingerprint) = 64", name="fingerprint_length"),
        sa.CheckConstraint("key_version >= 1", name="key_version_positive"),
        sa.CheckConstraint("state != 'LOCKED' OR attempts = 3", name="locked_attempts"),
        sa.CheckConstraint("state != 'PENDING' OR attempts < 3", name="pending_attempts"),
        schema="sbam",
    )
    for scope in ("tenant", "operator"):
        columns = ["tenant_id"] if scope == "tenant" else []
        predicate = sa.text("tenant_id IS NOT NULL" if scope == "tenant" else "tenant_id IS NULL")
        op.create_index(
            "uq_account_approvals_" + scope + "_request",
            "account_approvals",
            [*columns, "actor_id", "session_id", "idempotency_key"],
            unique=True,
            postgresql_where=predicate,
            schema="sbam",
        )
    op.create_table(
        "identity_provisioning_operations",
        *common(),
        sa.Column("source_kind", sa.String(16), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("request_snapshot", sa.JSON(), nullable=False),
        sa.Column("ownership_marker", sa.Uuid(), nullable=False),
        sa.Column("idp_subject", sa.String(255)),
        sa.Column("state", sa.String(24), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("lease_fence", sa.Integer(), nullable=False),
        sa.Column("lease_owner", sa.Uuid()),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("last_error_code", sa.String(64)),
        sa.CheckConstraint("row_version >= 1", name="row_version_positive"),
        sa.CheckConstraint(
            "state IN ('AWAITING_ACCEPTANCE','PENDING','PREPARED','ACTIVE','COMPLETE','FAILED')",
            name="state_valid",
        ),
        sa.CheckConstraint("source_kind IN ('APPROVAL','INVITATION')", name="source_kind_valid"),
        sa.CheckConstraint("attempts BETWEEN 0 AND 10", name="attempts_range"),
        sa.CheckConstraint("lease_fence >= 0", name="lease_fence_nonnegative"),
        sa.CheckConstraint(
            "(lease_owner IS NULL AND lease_until IS NULL) OR "
            "(lease_owner IS NOT NULL AND lease_until IS NOT NULL AND lease_fence > 0)",
            name="lease_pair",
        ),
        sa.CheckConstraint(
            "(state IN ('AWAITING_ACCEPTANCE','PENDING') AND idp_subject IS NULL) OR "
            "(state IN ('PREPARED','ACTIVE','COMPLETE') AND idp_subject IS NOT NULL) OR "
            "state = 'FAILED'",
            name="checkpoint_subject",
        ),
        sa.CheckConstraint(
            "idp_subject IS NULL OR length(idp_subject) > 0", name="subject_nonempty"
        ),
        schema="sbam",
    )
    op.create_index(
        "uq_identity_provisioning_source",
        "identity_provisioning_operations",
        ["source_kind", "source_id"],
        unique=True,
        schema="sbam",
    )
    op.create_index(
        "uq_identity_provisioning_marker",
        "identity_provisioning_operations",
        ["ownership_marker"],
        unique=True,
        schema="sbam",
    )
    op.create_index(
        "ix_identity_provisioning_due",
        "identity_provisioning_operations",
        ["state", "next_attempt_at"],
        schema="sbam",
    )
    for table in ("account_approvals", "identity_provisioning_operations"):
        op.create_index("ix_" + table + "_tenant_id", table, ["tenant_id"], schema="sbam")
        op.execute(f"ALTER TABLE sbam.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"""CREATE POLICY identity_scope ON sbam.{table} USING (
            current_setting('app.rls_bypass', true) = 'on' OR
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
        ) WITH CHECK (
            current_setting('app.rls_bypass', true) = 'on' OR
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
        )""")
    op.execute(
        """CREATE FUNCTION sbam.protect_identity_binding() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF (to_jsonb(NEW) - ARRAY['state','attempts','updated_at','row_version','lease_owner',
                'lease_until','lease_fence','next_attempt_at','last_error_code','idp_subject'])
            IS DISTINCT FROM
           (to_jsonb(OLD) - ARRAY['state','attempts','updated_at','row_version','lease_owner',
                'lease_until','lease_fence','next_attempt_at','last_error_code','idp_subject']) THEN
            RAISE EXCEPTION 'identity request binding is immutable' USING ERRCODE = '23514';
        END IF;
        IF TG_TABLE_NAME = 'identity_provisioning_operations' THEN
            IF OLD.idp_subject IS NOT NULL AND OLD.idp_subject IS DISTINCT FROM NEW.idp_subject THEN
                RAISE EXCEPTION 'operation identity is immutable' USING ERRCODE = '23514';
            END IF;
        END IF;
        RETURN NEW;
    END $$"""
    )
    for table in ("account_approvals", "identity_provisioning_operations"):
        op.execute(
            f"CREATE TRIGGER identity_binding BEFORE UPDATE ON sbam.{table} "
            "FOR EACH ROW EXECUTE FUNCTION sbam.protect_identity_binding()"
        )


def downgrade() -> None:
    op.drop_table("identity_provisioning_operations", schema="sbam")
    op.drop_table("account_approvals", schema="sbam")
    op.execute("DROP FUNCTION sbam.protect_identity_binding()")
