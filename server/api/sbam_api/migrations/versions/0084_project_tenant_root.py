"""Require an existing retained tenant for each project; preserve all IDs and rows.

Single small-table transactional path. Busy, large, filtered or inconsistent scopes refuse
without repair. No concurrent operational branch, IF NOT EXISTS adoption or live execution.
Local revision coordinated with auth; reallocate against fresh upstream before publication.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import sqlalchemy as sa
from alembic import op

revision: str = "0084_project_tenant_root"
down_revision: str | Sequence[str] | None = "0083_project_member_scope"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# DDL validation budget, not supported tenant count or a production capacity measurement.
MAX_ROWS_PER_TABLE = 10_000
CONSTRAINT = "fk_projects_tenant_id_tenants"


@contextmanager
def _window() -> Iterator[None]:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        raise RuntimeError("tenant-root corrective migration requires PostgreSQL")
    # A refusal rolls back this savepoint, including locks and local configuration. Never
    # mask its original SQL error by trying to execute restoration in an aborted block.
    with bind.begin_nested():
        previous = bind.execute(
            sa.text(
                "SELECT pg_catalog.current_setting('lock_timeout'), "
                "pg_catalog.current_setting('statement_timeout'), "
                "pg_catalog.current_setting('search_path')"
            )
        ).one()
        bind.execute(sa.text("SET LOCAL search_path=pg_catalog,pg_temp"))
        bind.execute(sa.text("SET LOCAL lock_timeout='1s'"))
        bind.execute(sa.text("SET LOCAL statement_timeout='30s'"))
        # Parent first; a second busy table aborts immediately rather than waiting while
        # holding the first. Never call from a request transaction holding domain rows.
        bind.execute(
            sa.text("LOCK TABLE sbam.tenants,sbam.projects IN ACCESS EXCLUSIVE MODE NOWAIT")
        )
        yield
        bind.execute(
            sa.text(
                "SELECT pg_catalog.set_config('lock_timeout',:lock,true), "
                "pg_catalog.set_config('statement_timeout',:statement,true), "
                "pg_catalog.set_config('search_path',:path,true)"
            ),
            {"lock": previous[0], "statement": previous[1], "path": previous[2]},
        )


def upgrade() -> None:
    with _window():
        bind = op.get_bind()
        typed = bind.scalar(
            sa.text(
                "SELECT count(*)=3 AND bool_and(a.attnotnull "
                "AND a.atttypid='pg_catalog.uuid'::pg_catalog.regtype "
                "AND c.relkind='r' AND NOT c.relispartition) "
                "FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid=a.attrelid "
                "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='sbam' AND NOT a.attisdropped AND a.attnum>0 "
                "AND ((c.relname='tenants' AND a.attname='id') "
                "OR (c.relname='projects' AND a.attname IN ('id','tenant_id')))"
            )
        )
        if not typed:
            raise RuntimeError("tenant/project keys must be nonnullable UUIDs on plain tables")
        inherited = bind.scalar(
            sa.text(
                "SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_inherits "
                "WHERE inhrelid IN ('sbam.tenants'::pg_catalog.regclass,"
                "'sbam.projects'::pg_catalog.regclass) OR inhparent IN "
                "('sbam.tenants'::pg_catalog.regclass,'sbam.projects'::pg_catalog.regclass))"
            )
        )
        if inherited:
            raise RuntimeError("tenant-root inheritance/partition layout requires separate review")
        filtered = bind.scalar(
            sa.text(
                "SELECT pg_catalog.row_security_active('sbam.tenants'::pg_catalog.regclass) "
                "OR pg_catalog.row_security_active('sbam.projects'::pg_catalog.regclass)"
            )
        )
        if filtered:
            raise RuntimeError("unfiltered maintenance scope required for tenant-root preflight")
        for query in (
            "SELECT count(*) FROM (SELECT 1 FROM sbam.tenants LIMIT :bound) AS limited",
            "SELECT count(*) FROM (SELECT 1 FROM sbam.projects LIMIT :bound) AS limited",
        ):
            size = bind.execute(sa.text(query), {"bound": MAX_ROWS_PER_TABLE + 1}).scalar_one()
            if size > MAX_ROWS_PER_TABLE:
                raise RuntimeError("tenant-root validation exceeds small-table migration budget")
        existing = bind.scalar(
            sa.text(
                "SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_constraint k "
                "JOIN pg_catalog.pg_attribute a ON a.attrelid=k.conrelid "
                "AND a.attname='tenant_id' AND a.attnum=ANY(k.conkey) "
                "WHERE k.conrelid='sbam.projects'::pg_catalog.regclass "
                "AND (k.conname=:name OR k.contype='f'))"
            ),
            {"name": CONSTRAINT},
        )
        if existing:
            raise RuntimeError("existing tenant-root constraint requires exact upgrade review")
        orphan = bind.scalar(
            sa.text(
                "SELECT EXISTS(SELECT 1 FROM sbam.projects p "
                "LEFT JOIN sbam.tenants t ON t.id=p.tenant_id WHERE t.id IS NULL)"
            )
        )
        if orphan:
            raise RuntimeError(
                "reconcile orphan project tenant roots before upgrade; no data repaired"
            )
        op.create_foreign_key(
            CONSTRAINT,
            "projects",
            "tenants",
            ["tenant_id"],
            ["id"],
            source_schema="sbam",
            referent_schema="sbam",
            ondelete="RESTRICT",
        )


def downgrade() -> None:
    """Explicit non-equivalent security rollback; IDs/data/member constraints remain."""
    with _window():
        op.drop_constraint(CONSTRAINT, "projects", schema="sbam", type_="foreignkey")
