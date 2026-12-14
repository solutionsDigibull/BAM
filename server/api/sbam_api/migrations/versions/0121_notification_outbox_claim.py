"""notification_outbox: claimed_at

Revision ID: 0121_notification_outbox_claim
Revises: 0120_tenant_email_policy
Create Date: 2026-12-15

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev; touch
only your module's tables; downgrade() undoes exactly this revision and nothing older.

AMBER, additive: `dispatch_pending` used to claim a batch and sink.send() every row inside one open
transaction, committing once at the end — a crash between a successful send and that commit loses
the "sent" marker, so the next pass resends. `claimed_at` lets the claim (and its attempt count) be
committed durably before any external effect is attempted, then each row finalizes (dispatched_at)
in its own short transaction, same shape as `email_outbox`'s existing lease column. New nullable
column on the already tenant-scoped `notification_outbox` table: it inherits that table's RLS and
ownership, no new policy or grant.

NUMBER IS PROVISIONAL: assign the real next number (and down_revision) at merge time.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0121_notification_outbox_claim"
down_revision: str | Sequence[str] | None = "0120_tenant_email_policy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "notification_outbox",
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        schema="sbam",
    )


def downgrade() -> None:
    op.drop_column("notification_outbox", "claimed_at", schema="sbam")
