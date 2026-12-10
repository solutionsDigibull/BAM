"""Join the upstream SOW-verification history with the database/auth rework chain.

Both histories keep their published identities and parents: `0084_sow_verification` (upstream, from
`0083_project_member_scope`) and `0084_project_tenant_root ... 0095_llm_admission_foundation`. A
merge revision has no DDL; Alembic applies whichever branch a database has not yet run, then this
revision. Nothing is renumbered, re-parented or dropped, and the downgrade splits the branches again
without touching either one's objects.
"""

from collections.abc import Sequence

revision: str = "0095_merge_sow_verification"
down_revision: str | Sequence[str] | None = (
    "0084_sow_verification",
    "0095_llm_admission_foundation",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Merge point only."""


def downgrade() -> None:
    """Merge point only."""
