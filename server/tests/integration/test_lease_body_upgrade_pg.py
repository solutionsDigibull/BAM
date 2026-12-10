"""Actual PG: lease routine body round-trip, tamper detection and the reviewed upgrade path.

Every case runs in one transaction that is rolled back, so the module-scoped fixture database is
left unchanged. The fixture strips the ALTER/REVOKE lines exactly as the lease fixture does (the
synthetic role setup is not production ownership); the body under test is the reviewed body.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from sbam_api.db.auth_lease_sql import (
    LEASE_SIGNATURE,
    LEASE_SQL,
    lease_body_current,
    lease_body_matches,
    lease_ddl,
    lease_reviewed_body,
)
from sbam_api.tenancy.provisioning import upgrade_lease_routine
from sqlalchemy import Connection, Engine, text

from .test_central_identity_security_pg import (
    _stack_up as _stack_up,  # owned PG, not the compose stack
)
from .test_guarded_session_mutations_pg import _base_database as _base_database
from .test_guarded_session_mutations_pg import database as _guarded_database  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def owner_engine(
    _guarded_database: tuple[Engine, Engine, Any],  # noqa: F811
) -> Iterator[Engine]:
    owner, _probe, _tables = _guarded_database
    yield owner


def _strip(statement: str) -> str:
    return "\n".join(
        line
        for line in statement.split("\n")
        if not line.startswith(("ALTER FUNCTION", "REVOKE ALL"))
    )


def _create_reviewed(connection: Connection, *, full: bool = False) -> None:
    """`full=True` keeps ALTER OWNER and REVOKE (needs the owner role; used where ownership is
    compared)."""
    connection.execute(text(f"DROP FUNCTION IF EXISTS {LEASE_SIGNATURE}"))
    for statement in lease_ddl():
        body = statement if full else _strip(statement)
        connection.exec_driver_sql(body, execution_options={"no_parameters": True})


def _ensure_owner_role(connection: Connection) -> None:
    # The reviewed upgrade keeps the ALTER ... OWNER TO bam_auth_owner line. The owned fixture has
    # no such role, so this creates a NOLOGIN one INSIDE the test transaction; the rollback
    # removes it.
    connection.exec_driver_sql(
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='bam_auth_owner') "
        "THEN CREATE ROLE bam_auth_owner NOLOGIN; END IF; END $$",
        execution_options={"no_parameters": True},
    )


def _create_tampered(connection: Connection, *, full: bool = False) -> None:
    # One changed body line (a comment inside $$ ... $$) is enough to change prosrc.
    tampered = LEASE_SQL.replace("AS $$", "AS $$\n-- tampered body\n", 1)
    tampered = tampered.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
    connection.exec_driver_sql(
        tampered if full else _strip(tampered),
        execution_options={"no_parameters": True},
    )


def _routine_facts(connection: Connection) -> tuple[Any, ...]:
    return tuple(
        connection.execute(
            text(
                "SELECT p.prosecdef, pg_get_userbyid(p.proowner), p.proacl::text, "
                "array_to_string(p.proconfig, ',') "
                "FROM pg_proc p WHERE p.oid = to_regprocedure(:sig)"
            ),
            {"sig": LEASE_SIGNATURE},
        ).one()
    )


def test_real_create_round_trips_to_the_reviewed_body(owner_engine: Engine) -> None:
    """Postgres stores the $$ body verbatim: the installed routine compares EQUAL, no false
    drift."""
    with owner_engine.connect() as connection:
        trans = connection.begin()
        try:
            _create_reviewed(connection)
            assert lease_body_current(connection) is True
            assert lease_body_matches(connection) is True
        finally:
            trans.rollback()


def test_tampered_body_is_detected(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        trans = connection.begin()
        try:
            _create_reviewed(connection)
            assert lease_body_matches(connection) is True
            _create_tampered(connection)
            assert lease_body_current(connection) is False
            assert lease_body_matches(connection) is False
        finally:
            trans.rollback()


def test_upgrade_restores_the_reviewed_body_and_keeps_owner_and_acl(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        trans = connection.begin()
        try:
            _ensure_owner_role(connection)
            _create_reviewed(connection, full=True)
            before = _routine_facts(connection)
            _create_tampered(connection, full=True)
            assert lease_body_current(connection) is False
            upgrade_lease_routine(connection)
            assert lease_body_current(connection) is True
            assert lease_body_matches(connection) is True
            # CREATE OR REPLACE keeps owner, security definer, search_path and ACL
            assert _routine_facts(connection)[:2] == before[:2]
            assert _routine_facts(connection)[3] == before[3]
            assert _routine_facts(connection)[2] == before[2]
        finally:
            trans.rollback()


def test_upgrade_refuses_when_the_routine_is_not_installed(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        trans = connection.begin()
        try:
            connection.execute(text(f"DROP FUNCTION IF EXISTS {LEASE_SIGNATURE}"))
            with pytest.raises(ValueError, match="not installed"):
                upgrade_lease_routine(connection)
        finally:
            trans.rollback()


def test_reviewed_body_is_the_text_between_the_dollar_delimiters() -> None:
    body = lease_reviewed_body()
    assert body.startswith("\n") or body.strip() != ""
    assert "$$" not in body


def test_non_owner_runtime_role_digest_check_passes_reviewed_and_refuses_tampered(
    owner_engine: Engine,
) -> None:
    """The boundary form runs as a NON-owner role with EXECUTE only (pg_proc is readable by
    PUBLIC)."""
    with owner_engine.connect() as connection:
        trans = connection.begin()
        try:
            _ensure_owner_role(connection)
            _create_reviewed(connection, full=True)
            connection.execute(text("CREATE ROLE lease_runtime_probe NOLOGIN"))
            connection.execute(text("GRANT USAGE ON SCHEMA bam_auth TO lease_runtime_probe"))
            connection.execute(
                text(f"GRANT EXECUTE ON FUNCTION {LEASE_SIGNATURE} TO lease_runtime_probe")
            )
            connection.execute(text("SET LOCAL ROLE lease_runtime_probe"))
            assert lease_body_matches(connection) is True
            connection.execute(text("RESET ROLE"))
            _create_tampered(connection, full=True)
            connection.execute(text("SET LOCAL ROLE lease_runtime_probe"))
            assert lease_body_matches(connection) is False
        finally:
            trans.rollback()
