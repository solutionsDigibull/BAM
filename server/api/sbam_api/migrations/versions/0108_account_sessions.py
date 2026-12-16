"""Account-level session state (a verified account that has not selected a workspace).

R-F2 gap: the central session admit ran only for a request with a tenant (or a platform operator),
so a session that never selected a workspace (`GET /me`, `GET /workspaces`) was never admitted and
a revoked or logged-out-everywhere cookie kept answering 200. `account_sessions` is the
idle/absolute state and the captured principal epoch / family generation of such a session, exactly
like `operator_sessions` (0104) but without an operator grant. Only the platform routines
(`db/platform_account_sql.py`) touch it; no runtime role has any privilege on it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0108_account_sessions"
down_revision: str | Sequence[str] | None = "0107_code_attempt_manifest_fk"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "account_sessions",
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
            "(revoked AND terminal_reason IS NOT NULL) OR "
            "(NOT revoked AND terminal_reason IS NULL)",
            name="ck_account_sessions_terminal",
        ),
        sa.ForeignKeyConstraint(
            ["family_id"], ["sbam.global_session_families.family_id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("family_id", name="pk_account_sessions"),
        schema="sbam",
    )


def downgrade() -> None:
    op.drop_table("account_sessions", schema="sbam")
