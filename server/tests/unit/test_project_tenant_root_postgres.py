"""Canonical0083->0084 migration proof, only in the explicit owned qualification fixture."""

import os
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from alembic import command
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from psycopg import sql
from sbam_api.db.migrate import config
from sbam_api.db.session import make_engine
from sbam_contracts.state_machines import ProjectPipelineState
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

DSN = os.environ.get("SCHEMA_CHECK_TEST_DSN")
OWNED_SOCKET = "/tmp/bam-q-9adc59-socket"  # noqa: S108 - exact owned fixture selector
BEFORE, THIS = "0083_project_member_scope", "0084_project_tenant_root"
A, B, PA, PB, UA, UB = (uuid.uuid4() for _ in range(6))


def migrate(url: str, direction: str, revision: str) -> None:
    cfg = config()
    cfg.set_main_option(
        "sqlalchemy.url",
        url.replace("postgresql://", "postgresql+psycopg://", 1).replace("%", "%%"),
    )
    getattr(command, direction)(cfg, revision)


def _drop(name: str) -> None:
    assert DSN is not None
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture(scope="module")
def template() -> Iterator[str]:
    if DSN is None:
        pytest.skip("no owned scratch PostgreSQL")
    parsed = make_url(DSN)
    if (
        parsed.username != "harness_owner"
        or parsed.database != "labcontrol"
        or parsed.host is not None
        or parsed.query != {"host": OWNED_SOCKET}
    ):
        # NOT RUN in CI: this fixture is qualified only against the owned local Unix-socket instance
        # (it asserts the owned-fixture marker and refuses any other database). CI hands it a TCP
        # DSN of an ephemeral service container it was never opted into, so it is skipped with that
        # reason, never relaxed. The local proof is retained (docs/runbooks/test-server-snapshot-*).
        pytest.skip(
            f"owned Unix-socket fixture only (got a {'TCP' if parsed.host else 'socket'} DSN); "
            "not opted into CI"
        )
    name = "root_base_" + uuid.uuid4().hex[:12]
    with psycopg.connect(DSN, autocommit=True) as conn:
        assert conn.execute(
            "SELECT current_setting('bam.fixed_login_fixture',true)"
        ).fetchone() == ("owned-9adc59",)
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = parsed.set(database=name).render_as_string(hide_password=False)
    try:
        migrate(url, "upgrade", BEFORE)
        with psycopg.connect(url) as conn:
            for tenant, project, user in ((A, PA, UA), (B, PB, UB)):
                conn.execute(
                    "INSERT INTO sbam.tenants(id,name,status,row_version)VALUES(%s,%s,'ACTIVE',1)",
                    (tenant, str(tenant)),
                )
                conn.execute(
                    "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,"
                    "row_version)VALUES(%s,%s,%s,'{}','ACTIVE',1)",
                    (user, tenant, str(user)),
                )
                _project(conn, project, tenant)
        yield name
    finally:
        _drop(name)


@pytest.fixture
def root_db(template: str) -> Iterator[str]:
    assert DSN is not None
    name = "root_case_" + uuid.uuid4().hex[:12]
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(name), sql.Identifier(template)
            )
        )
    try:
        yield make_url(DSN).set(database=name).render_as_string(hide_password=False)
    finally:
        _drop(name)


def _project(
    conn: psycopg.Connection[tuple[object, ...]], identity: uuid.UUID, tenant: uuid.UUID
) -> None:
    conn.execute(
        "INSERT INTO sbam.projects(id,tenant_id,name,state,status,row_version,"
        "allow_restricted)VALUES(%s,%s,%s,%s,'ACTIVE',1,false)",
        (identity, tenant, str(identity), next(iter(ProjectPipelineState)).value),
    )


def _head(conn: psycopg.Connection[tuple[object, ...]]) -> object:
    row = conn.execute("SELECT version_num FROM sbam.alembic_version").fetchone()
    assert row is not None
    return row[0]


def test_root_pg01_roundtrip_preserves_ids_members_and_exact_fk(root_db: str) -> None:
    member = uuid.uuid4()
    with psycopg.connect(root_db) as conn:
        conn.execute(
            "INSERT INTO sbam.project_members(id,tenant_id,project_id,user_id,role,row_version)"
            "VALUES(%s,%s,%s,%s,'FDE',1)",
            (member, A, PA, UA),
        )
        before = conn.execute("SELECT id,tenant_id FROM sbam.projects ORDER BY id").fetchall()
    migrate(root_db, "upgrade", THIS)
    with psycopg.connect(root_db) as conn:
        assert conn.execute(
            "SELECT convalidated,confdeltype FROM pg_constraint "
            "WHERE conrelid='sbam.projects'::regclass "
            "AND conname='fk_projects_tenant_id_tenants'"
        ).fetchone() == (True, "r")
        assert (
            conn.execute("SELECT id,tenant_id FROM sbam.projects ORDER BY id").fetchall() == before
        )
    with pytest.raises(psycopg.errors.ForeignKeyViolation), psycopg.connect(root_db) as conn:
        conn.execute("DELETE FROM sbam.tenants WHERE id=%s", (A,))
    migrate(root_db, "downgrade", BEFORE)
    with psycopg.connect(root_db) as conn:
        assert _head(conn) == BEFORE
        assert (
            conn.execute("SELECT id,tenant_id FROM sbam.projects ORDER BY id").fetchall() == before
        )
        assert conn.execute("SELECT id FROM sbam.project_members").fetchone() == (member,)
        names = {
            row[0]
            for row in conn.execute(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid='sbam.project_members'::regclass "
                "AND contype='f'"
            ).fetchall()
        }
        assert {"fk_project_members_tenant_project", "fk_project_members_tenant_user"} <= names
        assert len(names) == 4
    migrate(root_db, "upgrade", THIS)
    cfg = config()
    cfg.set_main_option(
        "sqlalchemy.url",
        root_db.replace("postgresql://", "postgresql+psycopg://", 1).replace("%", "%%"),
    )
    # Metadata tracks current single head, not the historical intermediate0084 schema.
    # Keep the roundtrip assertions above pinned to0084, then qualify the current head.
    command.upgrade(cfg, "head")
    command.check(cfg)


def test_root_pg02_orphan_refusal_keeps_old_head_and_all_rows(root_db: str) -> None:
    orphan, tenant = uuid.uuid4(), uuid.uuid4()
    with psycopg.connect(root_db) as conn:
        _project(conn, orphan, tenant)
    with pytest.raises(RuntimeError, match="orphan"):
        migrate(root_db, "upgrade", THIS)
    with psycopg.connect(root_db) as conn:
        assert _head(conn) == BEFORE
        assert conn.execute(
            "SELECT tenant_id FROM sbam.projects WHERE id=%s", (orphan,)
        ).fetchone() == (tenant,)
        assert conn.execute("SELECT count(*) FROM sbam.projects").fetchone() == (3,)


def test_root_pg03_busy_table_refuses_nowait_and_releases_first_table(root_db: str) -> None:
    with psycopg.connect(root_db) as writer:
        writer.execute("SELECT id FROM sbam.projects WHERE id=%s FOR UPDATE", (PA,))
        with pytest.raises(OperationalError) as caught:
            migrate(root_db, "upgrade", THIS)
        assert getattr(caught.value.orig, "sqlstate", None) == "55P03"
        assert writer.execute(
            "SELECT id FROM sbam.tenants WHERE id=%s FOR UPDATE NOWAIT", (A,)
        ).fetchone() == (A,)
        assert _head(writer) == BEFORE


def test_root_pg04_size_refusal_is_a_real_row_budget_not_capacity_claim(root_db: str) -> None:
    with psycopg.connect(root_db) as conn:
        conn.execute(
            "INSERT INTO sbam.tenants(id,name,status,row_version) "
            "SELECT gen_random_uuid(),'budget-'||n,'ACTIVE',1 FROM generate_series(1,10001)n"
        )
    with pytest.raises(RuntimeError, match="small-table"):
        migrate(root_db, "upgrade", THIS)
    with psycopg.connect(root_db) as conn:
        assert _head(conn) == BEFORE
        assert conn.execute("SELECT count(*) FROM sbam.tenants").fetchone() == (10003,)


@pytest.mark.parametrize(
    "alter",
    [
        "ALTER TABLE sbam.projects ALTER COLUMN tenant_id DROP NOT NULL",
        "CREATE TABLE sbam.inherited_projects() INHERITS(sbam.projects)",
    ],
)
def test_root_pg05_unexpected_nullable_or_inherited_shape_refuses(root_db: str, alter: str) -> None:
    with psycopg.connect(root_db) as conn:
        conn.execute(alter)
    with pytest.raises(RuntimeError, match=r"nonnullable|inheritance"):
        migrate(root_db, "upgrade", THIS)
    with psycopg.connect(root_db) as conn:
        assert _head(conn) == BEFORE
        assert conn.execute("SELECT count(*) FROM sbam.projects").fetchone() == (2,)


def test_root_pg06_unknown_existing_fk_is_not_silently_adopted(root_db: str) -> None:
    with psycopg.connect(root_db) as conn:
        conn.execute(
            "ALTER TABLE sbam.projects ADD CONSTRAINT operator_root_fk "
            "FOREIGN KEY(tenant_id) REFERENCES sbam.tenants(id) ON DELETE RESTRICT"
        )
    with pytest.raises(RuntimeError, match="existing tenant-root"):
        migrate(root_db, "upgrade", THIS)
    with psycopg.connect(root_db) as conn:
        assert _head(conn) == BEFORE
        assert conn.execute(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid='sbam.projects'::regclass AND contype='f'"
        ).fetchall() == [("operator_root_fk",)]


def test_root_pg07_filtered_preflight_refuses_instead_of_assuming_empty(root_db: str) -> None:
    role = "root_owner_" + uuid.uuid4().hex[:12]
    with psycopg.connect(root_db, autocommit=True) as conn:
        conn.execute(
            sql.SQL("CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS").format(sql.Identifier(role))
        )
        for table in ("tenants", "projects"):
            conn.execute(
                sql.SQL("ALTER TABLE {} OWNER TO {}").format(
                    sql.Identifier("sbam", table), sql.Identifier(role)
                )
            )
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA sbam TO {}").format(sql.Identifier(role)))
        conn.execute(
            "ALTER TABLE sbam.projects ENABLE ROW LEVEL SECURITY;"
            "ALTER TABLE sbam.projects FORCE ROW LEVEL SECURITY;"
            "CREATE POLICY deny_all ON sbam.projects USING(false)"
        )
    engine = make_engine(root_db, poolclass=NullPool)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(
                sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)).as_string()
            )
            revision = ScriptDirectory.from_config(config()).get_revision(THIS)
            assert revision is not None
            with pytest.raises(RuntimeError, match="unfiltered maintenance"):
                with Operations.context(MigrationContext.configure(conn)):
                    revision.module.upgrade()
            conn.exec_driver_sql("RESET ROLE")
        with psycopg.connect(root_db) as conn:
            assert _head(conn) == BEFORE
            assert conn.execute("SELECT count(*) FROM sbam.projects").fetchone() == (2,)
    finally:
        engine.dispose()
        with psycopg.connect(root_db, autocommit=True) as conn:
            conn.execute(
                sql.SQL("REASSIGN OWNED BY {} TO harness_owner").format(sql.Identifier(role))
            )
            conn.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
            conn.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
