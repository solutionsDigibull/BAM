"""code_attempts.manifest_id references sub_skill_manifests, not workflow_manifests (#1497).

0090 pointed `fk_code_attempts_manifest_scope` at `workflow_manifests`, but every writer (build
wiring, the compliance gate, the reuse step) stores a `sub_skill_manifests` id in `manifest_id`.
The reason is mechanical: `workflow_manifests` had the `(tenant_id, project_id, id)` key a
composite reference needs and `sub_skill_manifests` did not. So a real build's insert failed unless
a `workflow_manifests` row happened to share the id.

* adds `uq_sub_skill_manifests_tenant_id_project_id_id` (`id` is already the primary key, so the
  key can never be violated by existing rows);
* replaces the foreign key by one on `sub_skill_manifests`, validated in this revision. 0090 added
  its references NOT VALID to stage a lock-heavy rollout across 44 foreign keys; this is one key on
  a small table whose orphan scan runs first, so a separate validation step buys nothing.

Existing rows are never repaired: a `manifest_id` with no `sub_skill_manifests` row in the same
tenant and project refuses the upgrade (counts only, no row data) before any DDL, like 0090.
A row whose id is a real `sub_skill_manifests` id upgrades untouched.

The downgrade restores 0090's key on `workflow_manifests` as NOT VALID: rows written under this
revision hold `sub_skill_manifests` ids that the old target cannot validate, and a validated
restore would make the downgrade fail on exactly the data this revision makes legal. New writes
are checked against the old target again, which is the state #1497 describes as broken.

Frozen DDL: no model imports at migration runtime.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0113_code_attempt_manifest_fk"
down_revision: str | Sequence[str] | None = "0112_embedding_cache_scope"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FK = "fk_code_attempts_manifest_scope"
SCOPE_KEY = "uq_sub_skill_manifests_tenant_id_project_id_id"
COLUMNS = '("tenant_id","project_id","manifest_id")'
REFERENCED = '("tenant_id","project_id","id")'
ORPHAN_SCAN_TIMEOUT = "60s"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        raise RuntimeError("manifest scope migration requires PostgreSQL")
    bind.execute(sa.text("SET LOCAL lock_timeout='5s'"))
    bind.execute(sa.text(f"SET LOCAL statement_timeout='{ORPHAN_SCAN_TIMEOUT}'"))
    orphans = bind.scalar(
        sa.text(
            "SELECT count(*) FROM sbam.code_attempts c WHERE c.manifest_id IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM sbam.sub_skill_manifests m WHERE m.id = c.manifest_id "
            "AND m.tenant_id = c.tenant_id AND m.project_id = c.project_id)"
        )
    )
    if orphans:
        raise RuntimeError(
            f"{orphans} code_attempts row(s) have a manifest_id that is no sub_skill_manifests "
            f"row of their tenant and project (no repair attempted): {FK}"
        )
    bind.execute(sa.text(f'ALTER TABLE sbam.code_attempts DROP CONSTRAINT IF EXISTS "{FK}"'))
    bind.execute(
        sa.text(
            f'ALTER TABLE sbam.sub_skill_manifests ADD CONSTRAINT "{SCOPE_KEY}" '
            'UNIQUE ("tenant_id","project_id","id")'
        )
    )
    bind.execute(
        sa.text(
            f'ALTER TABLE sbam.code_attempts ADD CONSTRAINT "{FK}" FOREIGN KEY {COLUMNS} '
            f"REFERENCES sbam.sub_skill_manifests {REFERENCED}"
        )
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("SET LOCAL lock_timeout='5s'"))
    bind.execute(sa.text(f'ALTER TABLE sbam.code_attempts DROP CONSTRAINT IF EXISTS "{FK}"'))
    bind.execute(
        sa.text(f'ALTER TABLE sbam.sub_skill_manifests DROP CONSTRAINT IF EXISTS "{SCOPE_KEY}"')
    )
    bind.execute(
        sa.text(
            f'ALTER TABLE sbam.code_attempts ADD CONSTRAINT "{FK}" FOREIGN KEY {COLUMNS} '
            f"REFERENCES sbam.workflow_manifests {REFERENCED} NOT VALID"
        )
    )
