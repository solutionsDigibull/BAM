"""Retain the provider checkpoint independently of terminal failure (#1339).

Revision ID: 0080_provisioning_checkpoint
Revises: 0079_account_provisioning
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision = "0080_provisioning_checkpoint"
down_revision: str | Sequence[str] | None = "0079_account_provisioning"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    _preflight("upgrade")
    op.add_column(
        "identity_provisioning_operations", sa.Column("checkpoint", sa.String(24)), schema="sbam"
    )
    # Binding immutability excludes mutable checkpoint state, so backfill with the trigger
    # temporarily absent within the same migration transaction. Concurrent writers block on DDL.
    op.execute("DROP TRIGGER identity_binding ON sbam.identity_provisioning_operations")
    op.execute("UPDATE sbam.identity_provisioning_operations SET checkpoint = state")
    op.execute(
        "CREATE TRIGGER identity_binding BEFORE UPDATE ON sbam.identity_provisioning_operations "
        "FOR EACH ROW EXECUTE FUNCTION sbam.protect_identity_binding()"
    )
    op.alter_column("identity_provisioning_operations", "checkpoint", nullable=False, schema="sbam")
    for name, condition in (
        (
            "checkpoint_valid",
            "checkpoint IN ('AWAITING_ACCEPTANCE','PENDING','PREPARED','ACTIVE','COMPLETE')",
        ),
        ("state_checkpoint", "state = 'FAILED' OR state = checkpoint"),
        (
            "checkpoint_subject_retained",
            "(checkpoint IN ('AWAITING_ACCEPTANCE','PENDING') AND idp_subject IS NULL) OR "
            "(checkpoint IN ('PREPARED','ACTIVE','COMPLETE') AND idp_subject IS NOT NULL)",
        ),
    ):
        op.create_check_constraint(
            name, "identity_provisioning_operations", condition, schema="sbam"
        )
    # The existing immutable-binding trigger treats future columns as immutable by default.
    # Teach it explicitly that checkpoint is mutable, alongside its corresponding state.
    _binding_function(checkpoint=True)


def downgrade() -> None:
    _preflight("downgrade")
    for name in ("checkpoint_subject_retained", "state_checkpoint", "checkpoint_valid"):
        op.drop_constraint(
            op.f("ck_identity_provisioning_operations_" + name),
            "identity_provisioning_operations",
            type_="check",
            schema="sbam",
        )
    op.drop_column("identity_provisioning_operations", "checkpoint", schema="sbam")
    _binding_function(checkpoint=False)


def _binding_function(*, checkpoint: bool) -> None:
    extra = "'checkpoint'," if checkpoint else ""
    op.execute(f"""CREATE OR REPLACE FUNCTION sbam.protect_identity_binding() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF (to_jsonb(NEW) - ARRAY['state',{extra}'attempts','updated_at',
                'row_version','lease_owner',
                'lease_until','lease_fence','next_attempt_at','last_error_code','idp_subject'])
            IS DISTINCT FROM
           (to_jsonb(OLD) - ARRAY['state',{extra}'attempts','updated_at',
                'row_version','lease_owner',
                'lease_until','lease_fence','next_attempt_at','last_error_code','idp_subject']) THEN
            RAISE EXCEPTION 'identity request binding is immutable' USING ERRCODE = '23514';
        END IF;
        IF TG_TABLE_NAME = 'identity_provisioning_operations' THEN
            IF OLD.idp_subject IS NOT NULL AND OLD.idp_subject IS DISTINCT FROM NEW.idp_subject THEN
                RAISE EXCEPTION 'operation identity is immutable' USING ERRCODE = '23514';
            END IF;
        END IF;
        RETURN NEW;
    END $$""")


def _preflight(direction: str) -> None:
    connection = op.get_bind()
    connection.execute(
        sa.text("LOCK TABLE sbam.identity_provisioning_operations IN ACCESS EXCLUSIVE MODE")
    )
    if connection.scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM sbam.identity_provisioning_operations "
            "WHERE state = 'FAILED')"
        )
    ):
        raise RuntimeError(f"reconcile failed provisioning checkpoints before {direction}")
