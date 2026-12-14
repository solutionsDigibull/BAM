"""Canonical migration proof in an explicitly owned disposable PostgreSQL only."""

import os
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from alembic import command
from psycopg import sql
from sbam_api.db.migrate import config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

pytestmark = pytest.mark.integration
BEFORE, AFTER = "0084_project_tenant_root", "0085_customer_session_authority"
LEGACY_TENANT, LEGACY_USER = uuid4(), uuid4()


@pytest.fixture(scope="module", autouse=True)
def _stack_up() -> None:
    if (
        not os.environ.get("CENTRAL_AUTH_TEST_URL")
        or os.environ.get("CENTRAL_AUTH_DISPOSABLE_ACK") != "owned-synthetic"
    ):
        pytest.skip("explicit owned migration PostgreSQL fixture required")


def migrate(url: str, action: str, revision: str | None = None) -> None:
    cfg = config()
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    if action == "check":
        command.check(cfg)
    elif action == "upgrade":
        assert revision is not None
        command.upgrade(cfg, revision)
    else:
        assert action == "downgrade" and revision is not None
        command.downgrade(cfg, revision)


@pytest.fixture(scope="module")
def base() -> Iterator[tuple[Engine, Any, str]]:
    url = make_url(os.environ["CENTRAL_AUTH_TEST_URL"])
    if url.get_backend_name() != "postgresql" or url.database != "central_auth_bootstrap":
        pytest.fail("owned migration bootstrap target required")
    admin = create_engine(
        url, isolation_level="AUTOCOMMIT", poolclass=NullPool, hide_parameters=True
    )
    name = "auth_schema_base_" + uuid4().hex
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        value = url.set(database=name).render_as_string(hide_password=False)
        migrate(value, "upgrade", BEFORE)
        seeded = create_engine(value, poolclass=NullPool, hide_parameters=True)
        try:
            with seeded.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO sbam.tenants(id,name,status,row_version) "
                        "VALUES (:id,'legacy-preserved','ACTIVE',1)"
                    ),
                    {"id": LEGACY_TENANT},
                )
                conn.execute(
                    text(
                        "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,"
                        "status,row_version) "
                        "VALUES (:id,:tenant,:subject,'{}','ACTIVE',1)"
                    ),
                    {"id": LEGACY_USER, "tenant": LEGACY_TENANT, "subject": str(LEGACY_USER)},
                )
        finally:
            seeded.dispose()
        yield admin, url, name
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        admin.dispose()


@pytest.fixture
def target(base: tuple[Engine, Any, str]) -> Iterator[tuple[Engine, str]]:
    admin, url, template = base
    name = "auth_schema_case_" + uuid4().hex
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}" TEMPLATE "{template}"'))
    value = url.set(database=name).render_as_string(hide_password=False)
    engine = create_engine(value, poolclass=NullPool, hide_parameters=True)
    try:
        yield engine, value
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))


def test_auth_schema_pg_upgrade_drift_and_empty_roundtrip(target: tuple[Engine, str]) -> None:
    engine, url = target
    migrate(url, "upgrade", AFTER)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM sbam.alembic_version")) == AFTER
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM pg_tables WHERE schemaname='sbam' AND "
                    "tablename<>'alembic_version'"
                )
            )
            == 71
        )
        assert (
            conn.scalar(
                text(
                    "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON "
                    "c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname='sbam' AND NOT t.tgisinternal AND t.tgname LIKE "
                    "'%_security_%'"
                )
            )
            == 12
        )
    # Metadata drift is only checkable at the single head (later migrations extend the models).
    migrate(url, "upgrade", "head")
    migrate(url, "check")
    migrate(url, "downgrade", BEFORE)
    migrate(url, "upgrade", AFTER)
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT id,tenant_id,keycloak_sub,status FROM sbam.users WHERE id=:id"),
            {"id": LEGACY_USER},
        ).one()
        assert tuple(row) == (LEGACY_USER, LEGACY_TENANT, str(LEGACY_USER), "ACTIVE")
        assert conn.scalar(text("SELECT count(*) FROM sbam.global_principals")) == 0
        assert conn.scalar(text("SELECT count(*) FROM sbam.customer_session_admissions")) == 0
    # AFTER transition/retention assertions above deliberately remain at frozen0085.
    # Latest ORM metadata may include coordinated successors; compare only at head.
    migrate(url, "upgrade", "head")
    migrate(url, "check")


def test_auth_schema_pg_retained_row_refuses_downgrade_without_loss(
    target: tuple[Engine, str],
) -> None:
    engine, url = target
    migrate(url, "upgrade", AFTER)
    identity = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO "
                "sbam.global_principals(principal_id,account_state,principal_secu"
                "rity_epoch,row_version) VALUES (:id,'PENDING',1,1)"
            ),
            {"id": identity},
        )
    with pytest.raises(RuntimeError, match="retained session authority evidence"):
        migrate(url, "downgrade", BEFORE)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM sbam.alembic_version")) == AFTER
        assert (
            conn.scalar(
                text("SELECT count(*) FROM sbam.global_principals WHERE principal_id=:id"),
                {"id": identity},
            )
            == 1
        )
        assert (
            conn.scalar(text("SELECT to_regclass('sbam.customer_session_operations') IS NOT NULL"))
            is True
        )


def test_auth_schema_pg_existing_target_not_silently_adopted(target: tuple[Engine, str]) -> None:
    engine, url = target
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE sbam.identity_issuers(foreign_shape integer)"))
    with pytest.raises(RuntimeError, match="existing session authority object"):
        migrate(url, "upgrade", AFTER)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM sbam.alembic_version")) == BEFORE
        assert conn.scalar(text("SELECT to_regclass('sbam.global_principals') IS NULL")) is True


def test_auth_schema_pg_parent_busy_refuses_without_partial_tables(
    target: tuple[Engine, str],
) -> None:
    engine, url = target
    with engine.begin() as held:
        held.execute(text("LOCK TABLE sbam.tenants IN ROW EXCLUSIVE MODE"))
        with pytest.raises(OperationalError) as error:
            migrate(url, "upgrade", AFTER)
        assert getattr(error.value.orig, "sqlstate", None) == "55P03"
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM sbam.alembic_version")) == BEFORE
        assert conn.scalar(text("SELECT to_regclass('sbam.global_principals') IS NULL")) is True


def test_auth_schema_pg_unexpected_default_grants_refused_atomically(
    target: tuple[Engine, str], base: tuple[Engine, Any, str]
) -> None:
    engine, url = target
    role = "auth_schema_grantee_" + uuid4().hex
    with base[0].connect() as conn:
        conn.execute(text(f'CREATE ROLE "{role}" NOLOGIN'))
    try:
        with engine.begin() as conn:
            conn.execute(
                text(f'ALTER DEFAULT PRIVILEGES IN SCHEMA sbam GRANT SELECT ON TABLES TO "{role}"')
            )
        with pytest.raises(RuntimeError, match="unexpected session authority table grants"):
            migrate(url, "upgrade", AFTER)
        with engine.connect() as conn:
            assert conn.scalar(text("SELECT version_num FROM sbam.alembic_version")) == BEFORE
            assert conn.scalar(text("SELECT to_regclass('sbam.global_principals') IS NULL")) is True
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql(
                sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA sbam REVOKE SELECT ON TABLES FROM {}")
                .format(sql.Identifier(role))
                .as_string()
            )
        with base[0].connect() as conn:
            conn.execute(text(f'DROP ROLE "{role}"'))
