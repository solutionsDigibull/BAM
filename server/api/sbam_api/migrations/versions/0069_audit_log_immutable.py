"""audit_log_immutable

Revision ID: 0069_audit_log_immutable
Revises: 0068_runtime_role
Create Date: 2026-11-24

Rules (.claude/rules/shared-files.md): one revision per PR, generated after rebasing on dev;
touch only your module's tables; downgrade() undoes exactly this revision and nothing older.

#433 PR2: the runtime role `sbam_app` (0068) can no longer UPDATE or DELETE `audit_log`; TRUNCATE
was never granted. The append-only triggers stay as the second layer, and `sbam_app` is not the
owner, so it can't disable them. The outbox foreign key still works: the check runs as the owner.
Downgrade gives back exactly the two privileges revoked here. Without the role (a scratch
database outside the compose stack) both directions skip with a warning, as 0068 does.
"""

import logging
from collections.abc import Sequence

from alembic import op

log = logging.getLogger("alembic.runtime.migration")

revision: str = "0069_audit_log_immutable"
down_revision: str | Sequence[str] | None = "0068_runtime_role"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _applies() -> bool:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return False
    if not bind.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname = 'sbam_app'").first():
        log.warning(
            "role sbam_app does not exist: nothing to revoke. Run compose/postgres/roles.sh "
            "(the `db-roles` compose service does) and migrate again (#433)"
        )
        return False
    return True


def upgrade() -> None:
    if _applies():
        op.execute("REVOKE UPDATE, DELETE ON sbam.audit_log FROM sbam_app")


def downgrade() -> None:
    if _applies():
        op.execute("GRANT UPDATE, DELETE ON sbam.audit_log TO sbam_app")
