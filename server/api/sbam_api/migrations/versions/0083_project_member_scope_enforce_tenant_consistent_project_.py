"""Enforce tenant-consistent project membership (#1420).

One small-table transaction. Busy/large or inconsistent databases refuse rather than
repairing data or entering a concurrent-index recovery path. No live execution implied.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import sqlalchemy as sa
from alembic import op

revision: str = "0083_project_member_scope"
down_revision: str | Sequence[str] | None = "0082_invitation_subject_lookup"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


@contextmanager
def _window() -> Iterator[None]:
    bind = op.get_bind()
    previous = bind.execute(
        sa.text("SELECT current_setting('lock_timeout'), current_setting('statement_timeout')")
    ).one()
    bind.execute(sa.text("SET LOCAL lock_timeout = '1s'"))
    bind.execute(sa.text("SET LOCAL statement_timeout = '30s'"))
    # Never hold one table lock while waiting for another writer's table lock.
    bind.execute(
        sa.text(
            "LOCK TABLE sbam.projects, sbam.users, sbam.project_members "
            "IN ACCESS EXCLUSIVE MODE NOWAIT"
        )
    )
    yield
    # Later revisions in the same Alembic transaction keep their original settings.
    bind.execute(
        sa.text(
            "SELECT set_config('lock_timeout', :lock, true), "
            "set_config('statement_timeout', :statement, true)"
        ),
        {"lock": previous[0], "statement": previous[1]},
    )


def upgrade() -> None:
    with _window():
        typed = op.get_bind().scalar(
            sa.text(
                "SELECT count(*)=7 AND bool_and(a.attnotnull AND a.atttypid='uuid'::regtype) "
                "FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid "
                "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='sbam' "
                "AND NOT a.attisdropped AND ((c.relname IN ('projects','users') "
                "AND a.attname IN ('tenant_id','id')) OR (c.relname='project_members' "
                "AND a.attname IN ('tenant_id','project_id','user_id')))"
            )
        )
        if not typed:
            raise RuntimeError("project membership keys must be nonnullable UUID columns")
        mismatch = op.get_bind().scalar(
            sa.text(
                "SELECT EXISTS (SELECT 1 FROM sbam.project_members m "
                "LEFT JOIN sbam.projects p ON p.id = m.project_id "
                "LEFT JOIN sbam.users u ON u.id = m.user_id "
                "WHERE p.id IS NULL OR u.id IS NULL "
                "OR p.tenant_id IS DISTINCT FROM m.tenant_id "
                "OR u.tenant_id IS DISTINCT FROM m.tenant_id)"
            )
        )
        if mismatch:
            raise RuntimeError("reconcile project membership tenant mismatches before upgrade")
        for table in ("projects", "users"):
            op.create_unique_constraint(
                op.f(f"uq_{table}_tenant_id_id"), table, ["tenant_id", "id"], schema="sbam"
            )
        for column, parent, name in (
            ("project_id", "projects", "fk_project_members_tenant_project"),
            ("user_id", "users", "fk_project_members_tenant_user"),
        ):
            op.create_foreign_key(
                name,
                "project_members",
                parent,
                ["tenant_id", column],
                ["tenant_id", "id"],
                source_schema="sbam",
                referent_schema="sbam",
                ondelete="CASCADE",
            )


def downgrade() -> None:
    with _window():
        for name in ("fk_project_members_tenant_user", "fk_project_members_tenant_project"):
            op.drop_constraint(name, "project_members", schema="sbam", type_="foreignkey")
        for table in ("users", "projects"):
            op.drop_constraint(
                op.f(f"uq_{table}_tenant_id_id"), table, schema="sbam", type_="unique"
            )
