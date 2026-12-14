"""Server-authoritative customer session leases (M6): `user_sessions` and the logout-all horizon.

`user_sessions` is tenant-scoped (RESTRICT tenant FK, barrier-capable); `users.sessions_valid_after`
is the "logout everywhere" horizon. The downgrade refuses while either holds live security state:
dropping them would silently re-admit revoked sessions.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0092_user_sessions"
down_revision: str | Sequence[str] | None = "0091_scope_lineage_validate"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_sessions",
        sa.Column("issuer", sa.String(length=2048), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("keycloak_sid", sa.String(length=64), nullable=False),
        sa.Column("client_id", sa.String(length=255), nullable=True),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("authenticated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("step_up_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("idle_seconds", sa.Integer(), nullable=False),
        sa.Column("absolute_seconds", sa.Integer(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=64), nullable=True),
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
            "role IN ('sbam-fde','sbam-admin','super-admin')",
            name=op.f("ck_user_sessions_role_valid"),
        ),
        sa.CheckConstraint(
            "idle_seconds > 0 AND absolute_seconds >= idle_seconds",
            name=op.f("ck_user_sessions_limits"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["sbam.tenants.id"],
            name="fk_user_sessions_tenant_id_tenants",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_sessions")),
        sa.UniqueConstraint(
            "tenant_id",
            "issuer",
            "keycloak_sid",
            name=op.f("uq_user_sessions_tenant_id_issuer_keycloak_sid"),
        ),
        schema="sbam",
    )
    op.create_index(
        "ix_user_sessions_subject",
        "user_sessions",
        ["tenant_id", "issuer", "subject"],
        unique=False,
        schema="sbam",
    )
    op.create_index(
        op.f("ix_user_sessions_tenant_id"),
        "user_sessions",
        ["tenant_id"],
        unique=False,
        schema="sbam",
    )
    op.add_column(
        "users",
        sa.Column("sessions_valid_after", sa.DateTime(timezone=True), nullable=True),
        schema="sbam",
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.scalar(
        sa.text(
            "SELECT EXISTS(SELECT 1 FROM sbam.user_sessions) "
            "OR EXISTS(SELECT 1 FROM sbam.users WHERE sessions_valid_after IS NOT NULL)"
        )
    ):
        raise RuntimeError("live session security state retained; refusing downgrade")
    op.drop_column("users", "sessions_valid_after", schema="sbam")
    op.drop_index(op.f("ix_user_sessions_tenant_id"), table_name="user_sessions", schema="sbam")
    op.drop_index("ix_user_sessions_subject", table_name="user_sessions", schema="sbam")
    op.drop_table("user_sessions", schema="sbam")
