"""Existing-account membership invitations.

An invitation may now be a MEMBERSHIP invitation: it asks an account that ALREADY exists (a global
Keycloak identity with memberships in other tenants) to join this tenant, in exactly the roles the
invitation names. It is accepted only by that account while signed in (the verified email must equal
the invited address); the anonymous account-creation accept path ignores these rows entirely.
`membership` defaults to false, so every existing invitation keeps its meaning.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0100_membership_invitations"
down_revision: str | Sequence[str] | None = "0096_terminal_finance_resolution"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "invitations",
        sa.Column("membership", sa.Boolean(), server_default=sa.false(), nullable=False),
        schema="sbam",
    )


def downgrade() -> None:
    op.drop_column("invitations", "membership", schema="sbam")
