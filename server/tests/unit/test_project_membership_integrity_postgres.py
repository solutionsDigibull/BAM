"""DB02 actual migration/lock tests. SCHEMA_CHECK_TEST_DSN must name disposable PostgreSQL.

Each test clones an owned0082 template into a uniquely named database; no existing rows are changed.
"""

import os
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from alembic import command
from alembic.script import ScriptDirectory
from psycopg import sql
from psycopg.conninfo import make_conninfo
from sbam_api.db.migrate import config
from sbam_contracts.state_machines import ProjectPipelineState
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

DSN = os.environ.get("SCHEMA_CHECK_TEST_DSN")
BEFORE, THIS = "0082_invitation_subject_lookup", "0083_project_member_scope"
A, B, PA, PB, UA, UB = (uuid.uuid4() for _ in range(6))


def migrate(dsn: str, direction: str, revision: str) -> None:
    cfg = config()
    cfg.set_main_option(
        "sqlalchemy.url",
        dsn.replace("postgresql://", "postgresql+psycopg://", 1).replace("%", "%%"),
    )
    getattr(command, direction)(cfg, revision)


def drop(dsn: str, name: str) -> None:
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture(scope="module")
def template() -> Iterator[str]:
    if DSN is None:
        pytest.skip("SCHEMA_CHECK_TEST_DSN names no scratch PostgreSQL")
    name = "db02_base_" + uuid.uuid4().hex[:12]
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    dsn = make_url(DSN).set(database=name).render_as_string(hide_password=False)
    try:
        migrate(dsn, "upgrade", BEFORE)
        with psycopg.connect(dsn) as conn:
            for tenant, project, user in ((A, PA, UA), (B, PB, UB)):
                conn.execute(
                    "INSERT INTO sbam.tenants(id,name,status,row_version)VALUES(%s,%s,'ACTIVE',1)",
                    (tenant, str(tenant)),
                )
                conn.execute(
                    "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,"
                    "portal_roles,status,row_version)VALUES(%s,%s,%s,'{}','ACTIVE',1)",
                    (user, tenant, str(user)),
                )
                conn.execute(
                    "INSERT INTO sbam.projects(id,tenant_id,name,state,status,"
                    "row_version,allow_restricted)VALUES(%s,%s,%s,%s,'ACTIVE',1,false)",
                    (project, tenant, str(project), next(iter(ProjectPipelineState)).value),
                )
        yield name
    finally:
        drop(DSN, name)


@pytest.fixture
def db(template: str) -> Iterator[str]:
    assert DSN is not None
    name = "db02_case_" + uuid.uuid4().hex[:12]
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(name), sql.Identifier(template)
            )
        )
    try:
        yield make_conninfo(DSN, dbname=name)
    finally:
        drop(DSN, name)


def url(dsn: str) -> str:
    """Alembic needs a URL while psycopg accepts conninfo; preserve query socket options."""
    assert DSN is not None
    name = psycopg.conninfo.conninfo_to_dict(dsn)["dbname"]
    assert isinstance(name, str)
    return make_url(DSN).set(database=name).render_as_string(hide_password=False)


@pytest.fixture
def restricted_role(db: str) -> Iterator[str]:
    """Own a restricted role rather than depending on cluster-global sbam_app setup."""
    name = "db02_role_" + uuid.uuid4().hex[:12]
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute(
            sql.SQL("CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS").format(sql.Identifier(name))
        )
        try:
            conn.execute(sql.SQL("GRANT USAGE ON SCHEMA sbam TO {}").format(sql.Identifier(name)))
            conn.execute(
                sql.SQL("GRANT SELECT, INSERT, UPDATE ON sbam.project_members TO {}").format(
                    sql.Identifier(name)
                )
            )
            yield name
        finally:
            conn.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(name)))
            conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(name)))


def add(
    conn: psycopg.Connection[tuple[object, ...]], project: uuid.UUID = PA, user: uuid.UUID = UA
) -> None:
    conn.execute(
        "INSERT INTO sbam.project_members(id,tenant_id,project_id,"
        "user_id,role,row_version)VALUES(%s,%s,%s,%s,'FDE',1)",
        (uuid.uuid4(), A, project, user),
    )


@pytest.mark.parametrize("project,user", [(PB, UA), (PA, UB)])
def test_db02_t01_t02_t03_t04_pg_rejects_cross_scope(
    db: str, restricted_role: str, project: uuid.UUID, user: uuid.UUID
) -> None:
    migrate(url(db), "upgrade", THIS)
    with psycopg.connect(db) as conn:
        conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(restricted_role)))
        assert conn.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user"
        ).fetchone() == (False, False)
        add(conn)
    with pytest.raises(psycopg.errors.ForeignKeyViolation), psycopg.connect(db) as conn:
        conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(restricted_role)))
        add(conn, project, user)
    with pytest.raises(psycopg.errors.ForeignKeyViolation), psycopg.connect(db) as conn:
        conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(restricted_role)))
        conn.execute("UPDATE sbam.project_members SET tenant_id=%s", (B,))
    with psycopg.connect(db) as conn:
        assert conn.execute(
            "SELECT tenant_id,project_id,user_id FROM sbam.project_members"
        ).fetchall() == [(A, PA, UA)]


@pytest.mark.parametrize("table,parent", [("projects", PA), ("users", UA)])
def test_db02_t06_t08_pg_cascade_and_additive_downgrade(
    db: str, table: str, parent: uuid.UUID
) -> None:
    migrate(url(db), "upgrade", THIS)
    with psycopg.connect(db) as conn:
        add(conn)
        constraints = conn.execute(
            "SELECT conname,convalidated FROM pg_constraint "
            "WHERE conrelid='sbam.project_members'::regclass AND contype='f'"
        ).fetchall()
        assert len(constraints) == 4 and all(valid for _, valid in constraints)
        conn.execute(
            sql.SQL("DELETE FROM sbam.{} WHERE id=%s").format(sql.Identifier(table)), (parent,)
        )
        assert conn.execute("SELECT count(*) FROM sbam.project_members").fetchone() == (0,)
    migrate(url(db), "downgrade", BEFORE)
    with psycopg.connect(db) as conn:
        assert conn.execute(
            "SELECT count(*) FROM pg_constraint "
            "WHERE conrelid='sbam.project_members'::regclass AND contype='f'"
        ).fetchone() == (2,)


def test_db02_t07_historical_anomaly_refuses_without_repair(db: str) -> None:
    with psycopg.connect(db) as conn:
        add(conn, user=UB)
    with pytest.raises(RuntimeError, match="reconcile project membership"):
        migrate(url(db), "upgrade", THIS)
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT version_num FROM sbam.alembic_version").fetchone() == (BEFORE,)
        assert conn.execute("SELECT user_id FROM sbam.project_members").fetchone() == (UB,)
        assert conn.execute(
            "SELECT count(*) FROM pg_constraint WHERE conname='uq_users_tenant_id_id'"
        ).fetchone() == (0,)


def test_db02_t09_busy_table_refuses_without_partial_ddl(db: str) -> None:
    with psycopg.connect(db) as reader:
        reader.execute("SELECT id FROM sbam.projects")
        with pytest.raises(OperationalError, match="could not obtain lock"):
            migrate(url(db), "upgrade", THIS)
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT version_num FROM sbam.alembic_version").fetchone() == (BEFORE,)
        assert conn.execute(
            "SELECT count(*) FROM pg_constraint WHERE conname='uq_projects_tenant_id_id'"
        ).fetchone() == (0,)


def test_db02_t05_concurrent_duplicate_has_one_commit(db: str) -> None:
    migrate(url(db), "upgrade", THIS)
    with psycopg.connect(db) as first, psycopg.connect(db) as second:
        second.execute("SET LOCAL lock_timeout='3s'")
        pid = second.info.backend_pid
        add(first)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(add, second)
            deadline = time.monotonic() + 2
            while True:
                blocked = first.execute(
                    "SELECT cardinality(pg_blocking_pids(%s))>0", (pid,)
                ).fetchone()
                if blocked == (True,):
                    break
                assert time.monotonic() < deadline, "duplicate insert did not reach lock barrier"
                time.sleep(0.01)
            first.commit()
            with pytest.raises(psycopg.errors.UniqueViolation):
                future.result(timeout=4)
        second.rollback()
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM sbam.project_members").fetchone() == (1,)


def test_db02_t10_parent_delete_fences_waiting_member(db: str) -> None:
    migrate(url(db), "upgrade", THIS)
    with psycopg.connect(db) as parent, psycopg.connect(db) as child:
        child.execute("SET LOCAL lock_timeout='3s'")
        parent.execute("DELETE FROM sbam.projects WHERE id=%s", (PA,))
        pid = child.info.backend_pid
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(add, child)
            deadline = time.monotonic() + 2
            while parent.execute(
                "SELECT cardinality(pg_blocking_pids(%s))>0", (pid,)
            ).fetchone() != (True,):
                assert time.monotonic() < deadline, "child insert did not reach parent lock barrier"
                time.sleep(0.01)
            parent.commit()
            with pytest.raises(psycopg.errors.ForeignKeyViolation):
                future.result(timeout=4)
        child.rollback()
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM sbam.project_members").fetchone() == (0,)


def test_db02_t08_empty_database_upgrades_to_head(template: str) -> None:
    assert DSN is not None
    name = "db02_fresh_" + uuid.uuid4().hex[:12]
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    dsn = make_url(DSN).set(database=name).render_as_string(hide_password=False)
    try:
        migrate(dsn, "upgrade", "head")
        with psycopg.connect(dsn) as conn:
            # The current head, not THIS: a later migration moves the head on (#1434).
            head = ScriptDirectory.from_config(config()).get_current_head()
            assert conn.execute("SELECT version_num FROM sbam.alembic_version").fetchone() == (
                head,
            )
    finally:
        drop(DSN, name)


def test_db02_t11_nullable_key_drift_refuses(db: str) -> None:
    with psycopg.connect(db) as conn:
        conn.execute("ALTER TABLE sbam.project_members ALTER COLUMN tenant_id DROP NOT NULL")
    with pytest.raises(RuntimeError, match="nonnullable UUID"):
        migrate(url(db), "upgrade", THIS)
    with psycopg.connect(db) as conn:
        assert conn.execute("SELECT version_num FROM sbam.alembic_version").fetchone() == (BEFORE,)


def test_db02_t08_downgrade_preserves_member_and_scalar_keys(db: str) -> None:
    migrate(url(db), "upgrade", THIS)
    with psycopg.connect(db) as conn:
        add(conn)
    migrate(url(db), "downgrade", BEFORE)
    with psycopg.connect(db) as conn:
        assert conn.execute(
            "SELECT tenant_id,project_id,user_id FROM sbam.project_members"
        ).fetchall() == [(A, PA, UA)]
        assert conn.execute(
            "SELECT count(*) FROM pg_constraint "
            "WHERE conrelid='sbam.project_members'::regclass AND contype='f'"
        ).fetchone() == (2,)
