"""merge dev reconciliation

Revision ID: 0122_merge_dev_reconciliation
Revises: 0121_notification_outbox_claim, 0108_knowledge_verification
Create Date: 2026-12-15 12:52:44.596776

Unifies the two independent heads left by merging origin/dev into integration/local-20261211:
0121_notification_outbox_claim (this branch's own chain) and 0108_knowledge_verification (upstream
PR #1539, merged to dev under that same revision id before this reconciliation). Upstream's revision
id is kept exactly as it shipped, since another developer's database may already have it applied; a
rename here would silently orphan that history. No schema change of its own: both parents' columns
already exist once their own revisions have run.
"""

from collections.abc import Sequence

revision: str = "0122_merge_dev_reconciliation"
down_revision: str | Sequence[str] | None = (
    "0121_notification_outbox_claim",
    "0108_knowledge_verification",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
