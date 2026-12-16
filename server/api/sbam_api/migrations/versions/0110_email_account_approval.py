"""email_outbox accepts the ACCOUNT_APPROVAL kind (ADR 0050).

The five-minute privileged-account approval code is queued through the same durable outbox as the
invitation email. Only the kind check changes; the dispatcher already nulls `context` and
`rendered_body` (where the raw code lives until sent) on SENT and DEAD.

Revision ID: 0110_email_account_approval
Revises: 0109_platform_operations
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0110_email_account_approval"
down_revision: str | None = "0109_platform_operations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ck_email_outbox_kind_valid"


def upgrade() -> None:
    op.drop_constraint(op.f(NAME), "email_outbox", type_="check", schema="sbam")
    op.create_check_constraint(
        op.f(NAME), "email_outbox", "kind IN ('INVITATION', 'ACCOUNT_APPROVAL')", schema="sbam"
    )


def downgrade() -> None:
    op.execute("DELETE FROM sbam.email_outbox WHERE kind = 'ACCOUNT_APPROVAL'")
    op.drop_constraint(op.f(NAME), "email_outbox", type_="check", schema="sbam")
    op.create_check_constraint(op.f(NAME), "email_outbox", "kind IN ('INVITATION')", schema="sbam")
