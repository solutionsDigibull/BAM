"""Conditional0086 upgrade/refusal proof using the owned canonical migration fixture."""

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from alembic import command
from sbam_api.db.migrate import config
from sbam_contracts.state_machines import DocumentVersionState
from test_project_tenant_root_postgres import PA, PB, A, B, migrate

pytest_plugins = ("test_project_tenant_root_postgres",)
BEFORE, THIS = "0085_customer_session_authority", "0086_object_source_scope"
DA, DB, ARTIFACT, VERSION = (uuid.uuid4() for _ in range(4))


@pytest.fixture
def source_db(root_db: str) -> Iterator[str]:
    migrate(root_db, "upgrade", BEFORE)
    with psycopg.connect(root_db) as conn:
        for identity, tenant, project in ((DA, A, PA), (DB, B, PB)):
            conn.execute(
                "INSERT INTO sbam.documents(id,tenant_id,project_id,title,row_version)V"
                "ALUES(%s,%s,%s,'retained',1)",
                (identity, tenant, project),
            )
        conn.execute(
            "INSERT INTO sbam.artifacts(id,tenant_id,project_id,kind,storage_key,sh"
            "a256,size,content_type,is_frozen,row_version)VALUES(%s,%s,%s,'EXPORT',"
            "'retained-artifact',%s,4,'text/plain',true,1)",
            (ARTIFACT, A, PA, "a" * 64),
        )
        conn.execute(
            "INSERT INTO sbam.document_versions(id,tenant_id,project_id,document_id"
            ",state,storage_key,sha256,size,mime,row_version)VALUES(%s,%s,%s,%s,%s,"
            "'retained-version',%s,4,'text/plain',1)",
            (VERSION, A, PA, DA, next(iter(DocumentVersionState)).value, "b" * 64),
        )
    yield root_db


def head(conn: psycopg.Connection[tuple[object, ...]]) -> object:
    record = conn.execute("SELECT version_num FROM sbam.alembic_version").fetchone()
    assert record is not None
    return record[0]


def retained(conn: psycopg.Connection[tuple[object, ...]]) -> list[tuple[object, ...]]:
    return conn.execute(
        "SELECT id,tenant_id,project_id,storage_key,sha256 FROM sbam.artifacts "
        "UNION ALL SELECT id,tenant_id,project_id,storage_key,sha256 FROM sbam."
        "document_versions ORDER BY id"
    ).fetchall()


def invalid_artifact(conn: psycopg.Connection[tuple[object, ...]]) -> None:
    # Keep the retained frozen artifact immutable; probe scope with a distinct new row.
    conn.execute(
        "INSERT INTO sbam.artifacts(id,tenant_id,project_id,kind,storage_key,sha256,size,"
        "content_type,is_frozen,row_version) SELECT %s,%s,project_id,kind,"
        "storage_key||'-scope-probe',sha256,size,content_type,false,1 "
        "FROM sbam.artifacts WHERE id=%s",
        (uuid.uuid4(), B, ARTIFACT),
    )


def test_object_anchor_pg01_roundtrip_drift_and_existing_frozen_bytes_metadata(
    source_db: str,
) -> None:
    with psycopg.connect(source_db) as conn:
        before = retained(conn)
    migrate(source_db, "upgrade", THIS)
    with psycopg.connect(source_db) as conn:
        assert head(conn) == THIS and retained(conn) == before
        assert conn.execute(
            "SELECT count(*) FROM pg_constraint WHERE connamespace='sbam'::regnames"
            "pace AND conname=ANY(%s) AND convalidated",
            (
                [
                    "fk_artifacts_tenant_project",
                    "fk_documents_tenant_project",
                    "fk_documents_tenant_project_parent",
                    "fk_document_versions_tenant_project_document",
                ],
            ),
        ).fetchone() == (4,)
    cfg = config()
    cfg.set_main_option(
        "sqlalchemy.url",
        source_db.replace("postgresql://", "postgresql+psycopg://", 1).replace("%", "%%"),
    )
    migrate(source_db, "upgrade", "head")  # metadata drift is checkable only at the single head
    command.check(cfg)
    migrate(source_db, "downgrade", THIS)
    with pytest.raises(psycopg.errors.ForeignKeyViolation), psycopg.connect(source_db) as conn:
        invalid_artifact(conn)
    with pytest.raises(psycopg.errors.ForeignKeyViolation), psycopg.connect(source_db) as conn:
        conn.execute("UPDATE sbam.document_versions SET document_id=%s WHERE id=%s", (DB, VERSION))
    with psycopg.connect(source_db) as conn:
        assert conn.execute(
            "SELECT is_frozen FROM sbam.artifacts WHERE id=%s", (ARTIFACT,)
        ).fetchone() == (True,)
    migrate(source_db, "downgrade", BEFORE)
    with psycopg.connect(source_db) as conn:
        # The history now has an upstream branch (0084_sow_verification): after stepping back
        # across the merge a database legitimately holds both branch heads.
        versions = {r[0] for r in conn.execute("SELECT version_num FROM sbam.alembic_version")}
        assert BEFORE in versions and THIS not in versions and retained(conn) == before
    migrate(source_db, "upgrade", "head")
    command.check(cfg)


@pytest.mark.parametrize("kind", ["artifact", "document", "parent", "version"])
def test_object_anchor_pg02_legacy_scope_mismatch_refuses_no_repair(
    source_db: str, kind: str
) -> None:
    with psycopg.connect(source_db) as conn:
        if kind == "artifact":
            invalid_artifact(conn)
        elif kind == "document":
            conn.execute("UPDATE sbam.documents SET project_id=%s WHERE id=%s", (PB, DA))
        elif kind == "parent":
            conn.execute("UPDATE sbam.documents SET parent_document_id=%s WHERE id=%s", (DB, DA))
        else:
            conn.execute(
                "UPDATE sbam.document_versions SET document_id=%s WHERE id=%s", (DB, VERSION)
            )
        before = retained(conn)
    with pytest.raises(RuntimeError, match="orphan/scope mismatch"):
        migrate(source_db, "upgrade", THIS)
    with psycopg.connect(source_db) as conn:
        assert head(conn) == BEFORE and retained(conn) == before
        assert conn.execute(
            "SELECT count(*) FROM pg_constraint WHERE conname='uq_artifacts_tenant_"
            "id_project_id_id'"
        ).fetchone() == (0,)


def test_object_anchor_pg03_last_table_busy_refuses_without_partial_keys(source_db: str) -> None:
    with psycopg.connect(source_db) as blocker:
        blocker.execute("LOCK TABLE sbam.artifacts IN ROW EXCLUSIVE MODE")
        with pytest.raises(Exception, match="lock"):
            migrate(source_db, "upgrade", THIS)
    with psycopg.connect(source_db) as conn:
        assert head(conn) == BEFORE
        assert conn.execute(
            "SELECT count(*) FROM pg_constraint WHERE conname='uq_documents_tenant_"
            "id_project_id_id'"
        ).fetchone() == (0,)
        assert len(retained(conn)) == 2


def test_object_anchor_pg04_collision_refuses_without_adopting_or_deleting(source_db: str) -> None:
    with psycopg.connect(source_db) as conn:
        conn.execute("CREATE INDEX uq_documents_tenant_id_project_id_id ON sbam.documents(title)")
        before = retained(conn)
    with pytest.raises(RuntimeError, match="existing object-source"):
        migrate(source_db, "upgrade", THIS)
    with psycopg.connect(source_db) as conn:
        assert head(conn) == BEFORE and retained(conn) == before
        assert (
            conn.execute(
                "SELECT indexdef FROM pg_indexes WHERE schemaname='sbam' AND indexname="
                "'uq_documents_tenant_id_project_id_id'"
            ).fetchone()
            is not None
        )


def test_object_anchor_pg05_changed_nullable_shape_refuses(source_db: str) -> None:
    with psycopg.connect(source_db) as conn:
        conn.execute("ALTER TABLE sbam.artifacts ALTER COLUMN tenant_id DROP NOT NULL")
    with pytest.raises(RuntimeError, match="types/nullability"):
        migrate(source_db, "upgrade", THIS)
    with psycopg.connect(source_db) as conn:
        assert head(conn) == BEFORE and len(retained(conn)) == 2


def test_object_anchor_pg06_missing_parent_contract_refuses(source_db: str) -> None:
    with psycopg.connect(source_db) as conn:
        conn.execute("ALTER TABLE sbam.projects DROP CONSTRAINT fk_projects_tenant_id_tenants")
    with pytest.raises(RuntimeError, match="parent constraints required"):
        migrate(source_db, "upgrade", THIS)
    with psycopg.connect(source_db) as conn:
        assert head(conn) == BEFORE and len(retained(conn)) == 2


def test_object_anchor_pg07_actual_row_budget_refuses_without_capacity_claim(
    source_db: str,
) -> None:
    with psycopg.connect(source_db) as conn:
        conn.execute(
            "INSERT INTO sbam.artifacts(id,tenant_id,project_id,kind,storage_key,sha256,size,"
            "content_type,is_frozen,row_version) SELECT md5('owned-budget-'||n::text)::uuid,"
            "%s,%s,'EXPORT','owned-budget-'||n::text,%s,1,'text/plain',false,1 "
            "FROM generate_series(1,10001) n",
            (A, PA, "c" * 64),
        )
    with pytest.raises(RuntimeError, match="small-table migration budget"):
        migrate(source_db, "upgrade", THIS)
    with psycopg.connect(source_db) as conn:
        assert head(conn) == BEFORE
        assert conn.execute("SELECT count(*) FROM sbam.artifacts").fetchone() == (10002,)
        assert conn.execute(
            "SELECT count(*) FROM pg_constraint "
            "WHERE conname='uq_artifacts_tenant_id_project_id_id'"
        ).fetchone() == (0,)
