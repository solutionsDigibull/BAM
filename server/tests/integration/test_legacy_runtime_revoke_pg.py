"""Actual PG: R-F1-004 legacy runtime role gate (sbam_app must not write the authority tables).

Each case runs in a transaction that is rolled back, so the shared fixture is unchanged.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from sbam_api.db.boundary_probe import legacy_runtime_can_write, probe_command_boundary
from sbam_api.identity.production_boundary import _LEGACY_ROLE, _NO_WRITE, _ROUTINES
from sbam_api.tenancy import activate_routing
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from .test_central_identity_security_pg import (
    _stack_up as _stack_up,  # owned PG, not the compose stack
)
from .test_guarded_session_mutations_pg import _base_database as _base_database
from .test_guarded_session_mutations_pg import database as _guarded_database  # noqa: F401

pytestmark = pytest.mark.integration

_DEFAULT_LEGACY_GRANT = (
    "GRANT USAGE ON SCHEMA sbam TO sbam_app; "
    "GRANT SELECT, INSERT, UPDATE, DELETE ON sbam.customer_session_leases, "
    "sbam.customer_session_operations TO sbam_app"
)


@pytest.fixture(scope="module")
def owner_engine(_guarded_database: tuple[Engine, Engine, Any]) -> Iterator[Engine]:  # noqa: F811
    owner, _probe, _tables = _guarded_database
    yield owner


def _role(connection: Any) -> None:
    connection.exec_driver_sql(
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='sbam_app') "
        "THEN CREATE ROLE sbam_app NOLOGIN; END IF; END $$",
        execution_options={"no_parameters": True},
    )


def test_legacy_runtime_role_with_table_grants_is_detected(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        trans = connection.begin()
        try:
            _role(connection)
            for statement in _DEFAULT_LEGACY_GRANT.split("; "):
                connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
            assert (
                legacy_runtime_can_write(Session(bind=connection), _LEGACY_ROLE, _NO_WRITE) is True
            )
        finally:
            trans.rollback()


def test_after_revoke_the_legacy_runtime_role_cannot_write_the_authority_tables(
    owner_engine: Engine,
) -> None:
    with owner_engine.connect() as connection:
        trans = connection.begin()
        try:
            _role(connection)
            for statement in _DEFAULT_LEGACY_GRANT.split("; "):
                connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
            assert (
                legacy_runtime_can_write(Session(bind=connection), _LEGACY_ROLE, _NO_WRITE) is True
            )
            from sbam_api.tenancy.provisioning import revoke_legacy_runtime

            revoke_legacy_runtime(connection, _LEGACY_ROLE)
            assert (
                legacy_runtime_can_write(Session(bind=connection), _LEGACY_ROLE, _NO_WRITE) is False
            )
        finally:
            trans.rollback()


def test_column_level_insert_grant_is_detected_and_revoked(owner_engine: Engine) -> None:
    """`has_table_privilege` is false for a column-only INSERT grant, yet that role can still insert
    rows; the probe must see it, and the activation revoke must remove it."""
    from sbam_api.tenancy.provisioning import revoke_legacy_runtime

    with owner_engine.connect() as connection:
        trans = connection.begin()
        try:
            _role(connection)
            connection.exec_driver_sql(
                "GRANT USAGE ON SCHEMA sbam TO sbam_app", execution_options={"no_parameters": True}
            )
            column = connection.exec_driver_sql(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='sbam' AND table_name='customer_session_leases' "
                "ORDER BY ordinal_position LIMIT 1"
            ).scalar_one()
            connection.exec_driver_sql(
                f'GRANT INSERT ("{column}") ON sbam.customer_session_leases TO sbam_app',
                execution_options={"no_parameters": True},
            )
            table_level = connection.exec_driver_sql(
                "SELECT has_table_privilege('sbam_app','sbam.customer_session_leases','INSERT')"
            ).scalar_one()
            assert table_level is False  # the case the old probe missed
            session = Session(bind=connection)
            assert legacy_runtime_can_write(session, _LEGACY_ROLE, _NO_WRITE) is True
            revoke_legacy_runtime(connection, _LEGACY_ROLE)
            assert legacy_runtime_can_write(session, _LEGACY_ROLE, _NO_WRITE) is False
        finally:
            trans.rollback()


def test_column_level_insert_grant_is_flagged_by_the_command_principal_probe(
    owner_engine: Engine,
) -> None:
    """The COMMAND principal check claims no write capability on the authority tables, so a role
    holding INSERT on one column must read as col_insert (has_table_privilege alone says no)."""
    with owner_engine.connect() as connection:
        trans = connection.begin()
        try:
            connection.exec_driver_sql(
                "CREATE ROLE sbam_colinsert_probe NOLOGIN",
                execution_options={"no_parameters": True},
            )
            connection.exec_driver_sql(
                "GRANT USAGE ON SCHEMA sbam TO sbam_colinsert_probe",
                execution_options={"no_parameters": True},
            )
            connection.exec_driver_sql(  # _ROUTINES names bam_auth.*(...): needs USAGE to resolve
                "GRANT USAGE ON SCHEMA bam_auth TO sbam_colinsert_probe",
                execution_options={"no_parameters": True},
            )
            session = Session(bind=connection)
            connection.exec_driver_sql(
                "SET LOCAL ROLE sbam_colinsert_probe", execution_options={"no_parameters": True}
            )
            assert probe_command_boundary(session, _NO_WRITE, _ROUTINES).col_insert is False
            connection.exec_driver_sql("RESET ROLE", execution_options={"no_parameters": True})
            column = connection.exec_driver_sql(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='sbam' AND table_name='customer_session_leases' "
                "ORDER BY ordinal_position LIMIT 1"
            ).scalar_one()
            connection.exec_driver_sql(
                f'GRANT INSERT ("{column}") ON sbam.customer_session_leases '
                "TO sbam_colinsert_probe",
                execution_options={"no_parameters": True},
            )
            connection.exec_driver_sql(
                "SET LOCAL ROLE sbam_colinsert_probe", execution_options={"no_parameters": True}
            )
            assert probe_command_boundary(session, _NO_WRITE, _ROUTINES).col_insert is True
        finally:
            trans.rollback()


class _SavepointEngine:
    """Stands in for the owner engine: `begin()` yields THE SAME connection inside a savepoint that
    is rolled back, so main()'s revoke sees this test's grants and nothing it does survives."""

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    def begin(self) -> Any:
        from contextlib import contextmanager

        @contextmanager
        def scope() -> Iterator[Any]:
            savepoint = self._connection.begin_nested()
            try:
                yield self._connection
            finally:
                savepoint.rollback()

        return scope()


def test_activation_cli_revokes_and_proves_on_the_owner_database(
    owner_engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with owner_engine.connect() as connection:
        trans = connection.begin()
        try:
            _role(connection)
            for statement in _DEFAULT_LEGACY_GRANT.split("; "):
                connection.exec_driver_sql(statement, execution_options={"no_parameters": True})
            # Run main() on THIS connection (rolled back below); the DSN only needs to be present.
            monkeypatch.setenv("SBAM_OWNER_DSN", "postgresql://unused")
            monkeypatch.setattr(
                activate_routing, "make_engine", lambda _dsn: _SavepointEngine(connection)
            )
            # This fixture installs a SYNTHETIC caller_tenant_v1 stub (not the reviewed routine),
            # which the routine-drift proof correctly flags; drift has its own real-install test
            # (tests/api/test_routine_drift_postgres.py), so this test isolates the legacy-role
            # proof.
            monkeypatch.setattr(activate_routing, "activation_problems", lambda _c: [])
            assert activate_routing.main() == 0
            out = capsys.readouterr().out
            assert "no write access to the authority tables" in out
        finally:
            trans.rollback()
