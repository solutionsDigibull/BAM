"""Outbox retention (audit R19, ADR 0048): a legal hold and the purge scan index.

`legal_hold` marks a record that retention must never delete, whatever its state or age. The partial
index serves the purge scan (delivered and terminal-failure rows that are not held) without reading
the live queue. No privilege changes here: hard deletion is performed only by the reviewed platform
routine `bam_platform.purge_email_outbox_v1` (`db/platform_housekeeping_sql.py`).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0103_email_outbox_retention"
down_revision: str | Sequence[str] | None = "0102_revoke_core_delete"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "email_outbox",
        sa.Column("legal_hold", sa.Boolean(), server_default=sa.false(), nullable=False),
        schema="sbam",
    )
    op.create_index(
        "ix_email_outbox_retention",
        "email_outbox",
        ["state", "sent_at", "updated_at"],
        schema="sbam",
        postgresql_where=sa.text("legal_hold = false AND state IN ('SENT','DEAD')"),
    )


def downgrade() -> None:
    op.drop_index("ix_email_outbox_retention", table_name="email_outbox", schema="sbam")
    op.drop_column("email_outbox", "legal_hold", schema="sbam")
