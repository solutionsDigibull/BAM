# ruff: noqa: E501
"""Central authority cutover: retire the interim `user_sessions`, add operator grants and sessions.

* `user_sessions` (0092, the interim M6 enforcer) is DROPPED. One authority: every session is now
  admitted, held and revoked through `bam_auth` (tenant) / `bam_platform` (operator). Sessions that
  were live under the interim enforcer simply end; users sign in again (a fresh sid/admission).
  `users.sessions_valid_after` stays (unused, may hold history) so 0092's own downgrade guard holds.
* `operator_grants`: a platform operator (super-admin, no tenant) is authorised by an explicit,
  audited, revocable grant on its principal; a realm role in a token is never enough.
* `operator_sessions`: idle/absolute state and captured epochs of an operator IdP session. No
  tenant column: platform data, reachable only through the reviewed `bam_platform` routines.
Downgrade recreates an EMPTY `user_sessions` (nothing to restore) and drops the operator tables.
"""

import importlib
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0104_central_authority_cutover"
down_revision: str | Sequence[str] | None = "0103_email_outbox_retention"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index(op.f("ix_user_sessions_tenant_id"), table_name="user_sessions", schema="sbam")
    op.drop_index("ix_user_sessions_subject", table_name="user_sessions", schema="sbam")
    op.drop_table("user_sessions", schema="sbam")
    op.create_table(
        "operator_grants",
        sa.Column("principal_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("granted_by", sa.String(length=100), nullable=False),
        sa.Column("audit_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("row_version", sa.Integer(), nullable=False),
        sa.CheckConstraint("state IN ('ACTIVE','REVOKED')", name="ck_operator_grants_state"),
        sa.CheckConstraint(
            "(state='REVOKED') = (revoked_at IS NOT NULL)", name="ck_operator_grants_revoked"
        ),
        sa.ForeignKeyConstraint(
            ["principal_id"], ["sbam.global_principals.principal_id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["audit_id"],
            ["sbam.audit_log.id"],
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.PrimaryKeyConstraint("principal_id", name="pk_operator_grants"),
        schema="sbam",
    )
    op.create_table(
        "operator_sessions",
        sa.Column("family_id", sa.Uuid(), nullable=False),
        sa.Column("principal_epoch", sa.BigInteger(), nullable=False),
        sa.Column("family_generation", sa.BigInteger(), nullable=False),
        sa.Column("initial_auth_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_interactive_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked", sa.Boolean(), nullable=False),
        sa.Column("terminal_reason", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(revoked AND terminal_reason IS NOT NULL) OR (NOT revoked AND terminal_reason IS NULL)",
            name="ck_operator_sessions_terminal",
        ),
        sa.ForeignKeyConstraint(
            ["family_id"], ["sbam.global_session_families.family_id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("family_id", name="pk_operator_sessions"),
        schema="sbam",
    )


def downgrade() -> None:
    op.drop_table("operator_sessions", schema="sbam")
    op.drop_table("operator_grants", schema="sbam")
    # Recreate the (empty) interim table by replaying 0092's own definition, minus the column it
    # would add a second time.
    op.drop_column("users", "sessions_valid_after", schema="sbam")
    importlib.import_module("sbam_api.migrations.versions.0092_user_sessions").upgrade()
