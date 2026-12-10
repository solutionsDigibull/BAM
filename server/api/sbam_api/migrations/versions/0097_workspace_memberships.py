"""One account, several tenants: `users.keycloak_sub` is unique PER TENANT, not globally.

A person signs in once to the central identity provider and may belong to several customer
workspaces. Each membership is its own tenant-local `users` row (own `id`, roles, status, grants);
the account is the Keycloak subject. The global `uq_users_keycloak_sub` forbade a second row, so it
is replaced by `UNIQUE (tenant_id, keycloak_sub)`: a subject still has at most ONE row per tenant
(never "first duplicate wins") and the pair is the lookup key for a workspace selection. A plain
index on `keycloak_sub` keeps the reviewed membership-listing routine an index read.

Downgrade restores the global constraint and is refused while any subject has rows in more than one
tenant (collapsing memberships would silently destroy access).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0097_workspace_memberships"
down_revision: str | Sequence[str] | None = "0096_remove_guc_rls_policy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("uq_users_keycloak_sub", "users", type_="unique", schema="sbam")
    op.create_unique_constraint(
        "uq_users_tenant_keycloak_sub", "users", ["tenant_id", "keycloak_sub"], schema="sbam"
    )
    op.create_index("ix_users_keycloak_sub", "users", ["keycloak_sub"], schema="sbam")


def downgrade() -> None:
    bind = op.get_bind()
    shared = bind.scalar(
        sa.text(
            "SELECT count(*) FROM (SELECT keycloak_sub FROM sbam.users GROUP BY keycloak_sub "
            "HAVING count(*) > 1) d"
        )
    )
    if shared:
        raise RuntimeError("accounts with several tenant memberships exist: refusing to downgrade")
    op.drop_index("ix_users_keycloak_sub", table_name="users", schema="sbam")
    op.drop_constraint("uq_users_tenant_keycloak_sub", "users", type_="unique", schema="sbam")
    op.create_unique_constraint("uq_users_keycloak_sub", "users", ["keycloak_sub"], schema="sbam")
