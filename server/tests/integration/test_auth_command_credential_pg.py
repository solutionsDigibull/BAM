"""Actual C0 definer/LOGIN checks in an explicitly owned synthetic PostgreSQL only."""

import os
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import sql
from sbam_api.db.auth_command_sql import CREDENTIAL_SIGNATURE, credential_ddl
from sbam_api.tenancy.principal_registry import register_principal, retire_principal
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.principal_sessions import PrincipalBinding, PrincipalPurpose
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from . import test_central_identity_security_pg as central_fixture

_stack_up = central_fixture._stack_up
pytestmark = pytest.mark.integration
TENANT = UUID(int=71)


@pytest.fixture(scope="module")
def credential_world() -> Iterator[dict[str, Any]]:
    url = make_url(os.environ["CENTRAL_AUTH_TEST_URL"])
    if url.get_backend_name() != "postgresql" or url.database != "central_auth_bootstrap":
        pytest.fail("owned credential qualification bootstrap required")
    admin = create_engine(url, isolation_level="AUTOCOMMIT", poolclass=NullPool)
    database = "auth_credential_" + uuid4().hex[:12]
    prefix = "auth_c0_" + uuid4().hex[:8]
    names = [
        prefix + suffix
        for suffix in ("_auth", "_generic", "_read", "_wrongpurpose", "_expiry", "_retire")
    ]
    owners = ["bam_guard_owner", "bam_auth_owner"]
    created: list[str] = []
    engine: Engine | None = None
    db_created = False
    try:
        with admin.connect() as conn:
            for name in owners + names:
                assert (
                    conn.execute(
                        text("SELECT 1 FROM pg_roles WHERE rolname=:name"), {"name": name}
                    ).first()
                    is None
                )
                conn.exec_driver_sql(
                    sql.SQL(
                        "CREATE ROLE {} {} NOINHERIT NOSUPERUSER NOCREATEDB "
                        "NOCREATEROLE NOREPLICATION NOBYPASSRLS"
                    )
                    .format(sql.Identifier(name), sql.SQL("NOLOGIN" if name in owners else "LOGIN"))
                    .as_string()
                )
                created.append(name)
            conn.exec_driver_sql(
                sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)).as_string()
            )
            db_created = True
        target = url.set(database=database)
        engine = create_engine(target, poolclass=NullPool)
        purposes = [
            PrincipalPurpose.COMMAND,
            PrincipalPurpose.COMMAND,
            PrincipalPurpose.READ,
            PrincipalPurpose.READ,
        ]
        bindings = [
            PrincipalBinding(TENANT, name, database, i + 1, purpose)
            for i, (name, purpose) in enumerate(zip(names, purposes, strict=False))
        ]
        oids: dict[str, int] = {}
        with engine.begin() as conn:
            install_registry(conn)
            for binding in bindings:
                oid = conn.execute(
                    text("SELECT oid FROM pg_roles WHERE rolname=:name"), {"name": binding.login}
                ).scalar_one()
                oids[binding.login] = oid
                register_principal(
                    conn,
                    binding,
                    role_oid=oid,
                    valid_until=datetime.now(UTC) + timedelta(hours=1),
                    operation_id=uuid4(),
                )
            for statement in credential_ddl():
                conn.exec_driver_sql(statement, execution_options={"no_parameters": True})
            # Fixture-only explicit caller allowlist. Generic command/read are NOT granted.
            for role in (names[0], names[3], names[4], names[5]):
                conn.exec_driver_sql(
                    sql.SQL("GRANT USAGE ON SCHEMA bam_auth TO {}")
                    .format(sql.Identifier(role))
                    .as_string()
                )
                conn.exec_driver_sql(
                    sql.SQL("GRANT EXECUTE ON FUNCTION " + CREDENTIAL_SIGNATURE + " TO {}")
                    .format(sql.Identifier(role))
                    .as_string()
                )
        yield {"engine": engine, "url": target, "names": names, "bindings": bindings, "oids": oids}
    finally:
        if engine is not None:
            engine.dispose()
        with admin.connect() as conn:
            if db_created:
                conn.exec_driver_sql(
                    sql.SQL("DROP DATABASE {} WITH (FORCE)")
                    .format(sql.Identifier(database))
                    .as_string()
                )
            for name in reversed(created):
                conn.exec_driver_sql(
                    sql.SQL("DROP ROLE {}").format(sql.Identifier(name)).as_string()
                )
        admin.dispose()


def _connect(world: dict[str, Any], name: str) -> psycopg.Connection[Any]:
    return psycopg.connect(
        world["url"]
        .set(drivername="postgresql", username=name)
        .render_as_string(hide_password=False)
    )


def _args(world: dict[str, Any], index: int = 0) -> tuple[Any, ...]:
    binding = world["bindings"][index]
    return (
        TENANT,
        binding.credential_generation,
        binding.login,
        world["oids"][binding.login],
        binding.database,
    )


QUERY = "SELECT * FROM bam_auth.assert_credential_v1(%s,%s,%s,%s,%s)"


def test_auth_c0_pg_exact_trusted_login_receives_current_root_identity(
    credential_world: dict[str, Any],
) -> None:
    w = credential_world
    with _connect(w, w["names"][0]) as conn:
        row = conn.execute(QUERY, _args(w)).fetchone()
        assert row is not None
        assert row[:6] == (
            w["oids"][w["names"][0]],
            w["names"][0],
            w["url"].database,
            TENANT,
            1,
            "command",
        )
        assert row[6] == conn.info.backend_pid
        current = conn.execute("SELECT pg_current_xact_id()").fetchone()
        assert current is not None and int(row[7]) == int(current[0])
        assert row[8] < row[9]


@pytest.mark.parametrize("index", [1, 2])
def test_auth_c0_pg_generic_command_and_read_have_no_execute(
    credential_world: dict[str, Any], index: int
) -> None:
    w = credential_world
    with _connect(w, w["names"][index]) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(QUERY, _args(w, index))


@pytest.mark.parametrize(
    "field,value", [(0, UUID(int=72)), (1, 999), (2, "wrong_login"), (3, 1), (4, "wrong_database")]
)
def test_auth_c0_pg_wrong_binding_refuses_with_fixed_diagnostic(
    credential_world: dict[str, Any], field: int, value: Any
) -> None:
    w = credential_world
    args = list(_args(w))
    args[field] = value
    with _connect(w, w["names"][0]) as conn:
        with pytest.raises(
            psycopg.errors.InvalidAuthorizationSpecification,
            match="authentication credential scope unavailable",
        ):
            conn.execute(QUERY, args)


def test_auth_c0_pg_execute_alone_does_not_override_wrong_registry_purpose(
    credential_world: dict[str, Any],
) -> None:
    w = credential_world
    with _connect(w, w["names"][3]) as conn:
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            conn.execute(QUERY, _args(w, 3))


def test_auth_c0_pg_no_public_execute_or_raw_registry_access(
    credential_world: dict[str, Any],
) -> None:
    w = credential_world
    with w["engine"].connect() as conn:
        assert (
            conn.execute(
                text(
                    "SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                    "CROSS JOIN LATERAL aclexplode("
                    "COALESCE(p.proacl,acldefault('f',p.proowner))) a "
                    "WHERE n.nspname='bam_auth' AND a.grantee=0 AND a.privilege_type='EXECUTE'"
                )
            ).scalar_one()
            == 0
        )
    with _connect(w, w["names"][0]) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT * FROM bam_guard.principal_bindings")


def test_auth_c0_pg_expiry_during_registry_lock_wait_refuses_after_rollback(
    credential_world: dict[str, Any],
) -> None:
    w = credential_world
    name = w["names"][4]
    binding = PrincipalBinding(TENANT, name, w["url"].database, 99, PrincipalPurpose.COMMAND)
    until = datetime.now(UTC) + timedelta(seconds=2)
    with w["engine"].begin() as conn:
        oid = conn.execute(
            text("SELECT oid FROM pg_roles WHERE rolname=:name"), {"name": name}
        ).scalar_one()
        register_principal(conn, binding, role_oid=oid, valid_until=until, operation_id=uuid4())
    held = w["engine"].connect()
    transaction = held.begin()
    held.execute(
        text("SELECT role_oid FROM bam_guard.principal_bindings WHERE role_oid=:oid FOR UPDATE"),
        {"oid": oid},
    )

    def blocked() -> str:
        with _connect(w, name) as conn:
            conn.execute("SET statement_timeout='5000ms'")
            try:
                conn.execute(QUERY, (TENANT, 99, name, oid, w["url"].database))
            except psycopg.Error as error:
                return str(error.sqlstate)
            return "UNEXPECTED_ALLOW"

    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(blocked)
    try:
        deadline = time.monotonic() + 4
        waiting = False
        while time.monotonic() < deadline:
            with w["engine"].connect() as observer:
                waiting = bool(
                    observer.execute(
                        text(
                            "SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE datname=:db "
                            "AND usename=:role AND wait_event_type='Lock')"
                        ),
                        {"db": w["url"].database, "role": name},
                    ).scalar_one()
                )
            if waiting:
                break
            time.sleep(0.02)
        assert waiting and not future.done()
        while datetime.now(UTC) <= until:
            time.sleep(0.02)
        transaction.rollback()
        assert future.result(timeout=4) == "28000"
    finally:
        if transaction.is_active:
            transaction.rollback()
        held.close()
        executor.shutdown(wait=True)


def test_auth_c0_pg_committed_retirement_during_guard_wait_is_refused(
    credential_world: dict[str, Any],
) -> None:
    w = credential_world
    name = w["names"][5]
    binding = PrincipalBinding(TENANT, name, w["url"].database, 100, PrincipalPurpose.COMMAND)
    with w["engine"].begin() as conn:
        oid = conn.execute(
            text("SELECT oid FROM pg_roles WHERE rolname=:name"), {"name": name}
        ).scalar_one()
        register_principal(
            conn,
            binding,
            role_oid=oid,
            valid_until=datetime.now(UTC) + timedelta(hours=1),
            operation_id=uuid4(),
        )
    held = w["engine"].connect()
    transaction = held.begin()
    operation = uuid4()
    retire_principal(held, role_oid=oid, operation_id=operation)

    def blocked() -> tuple[str, str]:
        with _connect(w, name) as conn:
            conn.execute("SET statement_timeout='5000ms'")
            try:
                conn.execute(QUERY, (TENANT, 100, name, oid, w["url"].database))
            except psycopg.Error as error:
                return str(error.sqlstate), str(error.diag.message_primary)
            return "UNEXPECTED_ALLOW", ""

    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(blocked)
    try:
        deadline = time.monotonic() + 4
        waiting = False
        while time.monotonic() < deadline:
            with w["engine"].connect() as observer:
                waiting = bool(
                    observer.execute(
                        text(
                            "SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE datname=:db "
                            "AND usename=:role AND wait_event_type='Lock')"
                        ),
                        {"db": w["url"].database, "role": name},
                    ).scalar_one()
                )
            if waiting:
                break
            time.sleep(0.02)
        assert waiting and not future.done()
        transaction.commit()
        assert future.result(timeout=4) == ("28000", "authentication credential scope unavailable")
        with w["engine"].connect() as observer:
            assert observer.execute(
                text(
                    "SELECT state,last_operation_id FROM bam_guard.principal_bindings "
                    "WHERE role_oid=:oid"
                ),
                {"oid": oid},
            ).one() == ("RETIRED", operation)
    finally:
        if transaction.is_active:
            transaction.rollback()
        held.close()
        executor.shutdown(wait=True)
