"""Scoped existing object-source anchors; preserve identifiers, bytes and scalar FKs.

One bounded transactional path, no repairs/partial adoption/concurrent branch. Conditional
LOCAL numbering after auth0085; recheck/reallocate against upstream before publication.
"""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import sqlalchemy as sa
from alembic import op

revision: str = "0086_object_source_scope"
down_revision: str | Sequence[str] | None = "0085_customer_session_authority"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MAX_ROWS_PER_TABLE = 10_000  # validation budget, never a supported tenant/capacity count
TABLES = ("tenants", "projects", "documents", "document_versions", "artifacts")
KEY_TABLES = ("documents", "document_versions", "artifacts")
FOREIGN_KEYS = (
    (
        "fk_artifacts_tenant_project",
        "artifacts",
        "projects",
        ("tenant_id", "project_id"),
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "fk_documents_tenant_project",
        "documents",
        "projects",
        ("tenant_id", "project_id"),
        ("tenant_id", "id"),
        "RESTRICT",
    ),
    (
        "fk_documents_tenant_project_parent",
        "documents",
        "documents",
        ("tenant_id", "project_id", "parent_document_id"),
        ("tenant_id", "project_id", "id"),
        None,
    ),
    (
        "fk_document_versions_tenant_project_document",
        "document_versions",
        "documents",
        ("tenant_id", "project_id", "document_id"),
        ("tenant_id", "project_id", "id"),
        None,
    ),
)


def _key(table: str) -> str:
    return "uq_" + table + "_tenant_id_project_id_id"


@contextmanager
def _window() -> Iterator[sa.Connection]:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        raise RuntimeError("object-source corrective migration requires PostgreSQL")
    with bind.begin_nested():
        previous = bind.execute(
            sa.text(
                "SELECT pg_catalog.current_setting('lock_timeout'),"
                "pg_catalog.current_setting('statement_timeout'),"
                "pg_catalog.current_setting('search_path')"
            )
        ).one()
        bind.execute(sa.text("SET LOCAL search_path=pg_catalog,pg_temp"))
        bind.execute(sa.text("SET LOCAL lock_timeout='1s'"))
        bind.execute(sa.text("SET LOCAL statement_timeout='30s'"))
        # Freeze roots then existing source parents/children; NOWAIT refuses old writers.
        bind.execute(
            sa.text(
                "LOCK TABLE sbam.tenants,sbam.projects,sbam.documents,sbam.document_versions,"
                "sbam.artifacts IN ACCESS EXCLUSIVE MODE NOWAIT"
            )
        )
        yield bind
        bind.execute(
            sa.text(
                "SELECT pg_catalog.set_config('lock_timeout',:lock,true),"
                "pg_catalog.set_config('statement_timeout',:statement,true),"
                "pg_catalog.set_config('search_path',:path,true)"
            ),
            {"lock": previous[0], "statement": previous[1], "path": previous[2]},
        )


def _preflight(bind: sa.Connection) -> None:
    typed = bind.scalar(
        sa.text(
            "SELECT count(*)=14 AND coalesce(bool_and("
            "a.atttypid='pg_catalog.uuid'::pg_catalog.regtype AND c.relkind='r' "
            "AND NOT c.relispartition AND a.attnotnull="
            "NOT(c.relname='documents' AND a.attname='parent_document_id')),false) "
            "FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid=a.attrelid "
            "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='sbam' AND a.attnum>0 AND NOT a.attisdropped AND ("
            "(c.relname='tenants' AND a.attname='id') OR "
            "(c.relname='projects' AND a.attname IN ('tenant_id','id')) OR "
            "(c.relname='documents' AND a.attname IN "
            "('tenant_id','project_id','id','parent_document_id')) OR "
            "(c.relname='document_versions' AND a.attname IN "
            "('tenant_id','project_id','id','document_id')) OR "
            "(c.relname='artifacts' AND a.attname IN ('tenant_id','project_id','id')))"
        )
    )
    if not typed:
        raise RuntimeError("object-source key types/nullability/plain-table shape differ")
    inherited = bind.scalar(
        sa.text(
            "SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_inherits i "
            "JOIN pg_catalog.pg_class c ON c.oid=i.inhrelid OR c.oid=i.inhparent "
            "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='sbam' AND c.relname=ANY(:tables))"
        ),
        {"tables": list(TABLES)},
    )
    filtered = bind.scalar(
        sa.text(
            "SELECT bool_or(pg_catalog.row_security_active(c.oid)) "
            "FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='sbam' AND c.relname=ANY(:tables)"
        ),
        {"tables": list(TABLES)},
    )
    if inherited or filtered:
        raise RuntimeError("unfiltered non-inherited maintenance scope required")
    for query in (
        "SELECT count(*) FROM (SELECT 1 FROM sbam.tenants LIMIT :bound) AS limited",
        "SELECT count(*) FROM (SELECT 1 FROM sbam.projects LIMIT :bound) AS limited",
        "SELECT count(*) FROM (SELECT 1 FROM sbam.documents LIMIT :bound) AS limited",
        "SELECT count(*) FROM (SELECT 1 FROM sbam.document_versions LIMIT :bound) AS limited",
        "SELECT count(*) FROM (SELECT 1 FROM sbam.artifacts LIMIT :bound) AS limited",
    ):
        size = bind.scalar(sa.text(query), {"bound": MAX_ROWS_PER_TABLE + 1})
        if size is None or size > MAX_ROWS_PER_TABLE:
            raise RuntimeError("object-source validation exceeds small-table migration budget")
    parents = bind.execute(
        sa.text(
            "SELECT k.conname,pg_catalog.pg_get_constraintdef(k.oid),k.convalidated "
            "FROM pg_catalog.pg_constraint k WHERE k.conrelid='sbam.projects'::pg_catalog.regclass "
            "AND k.conname IN ('fk_projects_tenant_id_tenants','uq_projects_tenant_id_id')"
        )
    ).all()
    if set(parents) != {
        (
            "fk_projects_tenant_id_tenants",
            "FOREIGN KEY (tenant_id) REFERENCES sbam.tenants(id) ON DELETE RESTRICT",
            True,
        ),
        ("uq_projects_tenant_id_id", "UNIQUE (tenant_id, id)", True),
    }:
        raise RuntimeError("reviewed project/tenant parent constraints required")
    reserved = [item[0] for item in FOREIGN_KEYS] + [_key(table) for table in KEY_TABLES]
    collision = bind.scalar(
        sa.text(
            "SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_constraint k "
            "JOIN pg_catalog.pg_namespace n ON n.oid=k.connamespace "
            "WHERE n.nspname='sbam' AND k.conname=ANY(:names)) OR "
            "EXISTS(SELECT 1 FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='sbam' AND c.relname=ANY(:names)) OR "
            "EXISTS(SELECT 1 FROM pg_catalog.pg_constraint k "
            "JOIN pg_catalog.pg_class c ON c.oid=k.conrelid "
            "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='sbam' AND c.relname=ANY(:key_tables) AND k.contype='f' "
            "AND EXISTS(SELECT 1 FROM pg_catalog.pg_attribute a "
            "WHERE a.attrelid=c.oid AND a.attname='tenant_id' AND a.attnum=ANY(k.conkey)))"
        ),
        {"names": reserved, "key_tables": list(KEY_TABLES)},
    )
    if collision:
        raise RuntimeError("existing object-source constraints/indexes require exact review")
    for query in (
        "SELECT EXISTS(SELECT 1 FROM sbam.projects p LEFT JOIN sbam.tenants t "
        "ON t.id=p.tenant_id WHERE t.id IS NULL)",
        "SELECT EXISTS(SELECT 1 FROM sbam.artifacts a LEFT JOIN sbam.projects p ON "
        "p.id=a.project_id AND p.tenant_id=a.tenant_id WHERE p.id IS NULL)",
        "SELECT EXISTS(SELECT 1 FROM sbam.documents d LEFT JOIN sbam.projects p ON "
        "p.id=d.project_id AND p.tenant_id=d.tenant_id WHERE p.id IS NULL)",
        "SELECT EXISTS(SELECT 1 FROM sbam.documents d LEFT JOIN sbam.documents p ON "
        "p.id=d.parent_document_id AND p.tenant_id=d.tenant_id AND p.project_id=d.project_id "
        "WHERE d.parent_document_id IS NOT NULL AND p.id IS NULL)",
        "SELECT EXISTS(SELECT 1 FROM sbam.document_versions v LEFT JOIN sbam.documents d ON "
        "d.id=v.document_id AND d.tenant_id=v.tenant_id AND d.project_id=v.project_id "
        "WHERE d.id IS NULL)",
    ):
        if bind.scalar(sa.text(query)):
            raise RuntimeError("object-source orphan/scope mismatch; no rows repaired")


def upgrade() -> None:
    with _window() as bind:
        _preflight(bind)
        for table in KEY_TABLES:
            op.create_unique_constraint(
                _key(table), table, ["tenant_id", "project_id", "id"], schema="sbam"
            )
        for name, source, target, columns, parents, deletion in FOREIGN_KEYS:
            op.create_foreign_key(
                name,
                source,
                target,
                list(columns),
                list(parents),
                source_schema="sbam",
                referent_schema="sbam",
                ondelete=deletion,
            )


def downgrade() -> None:
    """Explicit non-equivalent security rollback. No CASCADE, row deletion or blob access."""
    with _window():
        for name, source, _target, _columns, _parents, _deletion in reversed(FOREIGN_KEYS):
            op.drop_constraint(name, source, schema="sbam", type_="foreignkey")
        for table in reversed(KEY_TABLES):
            op.drop_constraint(_key(table), table, schema="sbam", type_="unique")
