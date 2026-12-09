"""Dedupe keyed platform (NULL-tenant) audit rows (audit R14).

`UNIQUE (tenant_id, entity_type, entity_id, idempotency_key)` never matches two rows whose
tenant_id is NULL, so a retried platform event wrote a second row. A partial unique index closes it
for rows that carry an idempotency key. `audit_log` is append-only, so this migration never deletes
or edits a row: if keyed duplicates already exist it stops with their count and an operator decides.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0101_audit_platform_idempotency"
down_revision: str | Sequence[str] | None = "0100_membership_invitations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX = "uq_audit_log_platform_idempotency"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":  # SQLite (tests) builds from the models
        return
    dupes = bind.execute(
        sa.text("""
            SELECT count(*) FROM (
              SELECT 1 FROM sbam.audit_log
              WHERE tenant_id IS NULL AND idempotency_key IS NOT NULL
              GROUP BY entity_type, coalesce(entity_id, ''), idempotency_key
              HAVING count(*) > 1
            ) d
            """)
    ).scalar_one()
    if dupes:
        raise RuntimeError(
            f"{dupes} keyed platform audit event(s) already have duplicates; audit_log is "
            "append-only so none is removed. Review them and decide before this migration."
        )
    op.execute(f"""
        CREATE UNIQUE INDEX {INDEX} ON sbam.audit_log
          (entity_type, coalesce(entity_id, ''), idempotency_key)
          WHERE tenant_id IS NULL AND idempotency_key IS NOT NULL
        """)


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"DROP INDEX IF EXISTS sbam.{INDEX}")
