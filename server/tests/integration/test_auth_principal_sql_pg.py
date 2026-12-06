"""Verified-self epoch transitions; no administrator or real proof-ingress acceptance."""

import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import psycopg
import pytest
from psycopg import sql
from sbam_api.db.auth_identity_sql import IDENTITY_SIGNATURE
from sbam_api.db.auth_principal_sql import PRINCIPAL_SIGNATURE, principal_ddl
from sqlalchemy import text

from . import test_auth_revocation_sql_pg as family_fixture
from .test_auth_command_credential_pg import _connect

_stack_up = family_fixture._stack_up
credential_world = family_fixture.credential_world
revoke_world = family_fixture.revoke_world
intent = family_fixture.intent
pytestmark = pytest.mark.integration
QUERY = (
    "SELECT * FROM bam_auth.revoke_principal_v1("
    "%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
)
READ = "SELECT * FROM bam_auth.lock_identity_v1(" "%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"


@pytest.fixture(scope="module")
def principal_world(revoke_world: dict[str, Any]) -> Iterator[dict[str, Any]]:
    w = revoke_world
    with w["engine"].begin() as c:
        for statement in principal_ddl():
            c.exec_driver_sql(statement, execution_options={"no_parameters": True})
        c.exec_driver_sql(
            sql.SQL("GRANT EXECUTE ON FUNCTION " + PRINCIPAL_SIGNATURE + " TO {}")
            .format(sql.Identifier(w["names"][0]))
            .as_string()
        )
    yield w


@pytest.mark.parametrize("action", ["REVOKE_ALL", "DISABLE_PRINCIPAL"])
def test_principal_sql_pg_atomic_epoch_audit_replay_and_old_capture_denial(
    principal_world: dict[str, Any], intent: tuple[Any, ...], action: str
) -> None:
    w = principal_world
    with _connect(w, w["names"][0]) as c:
        assert c.execute(QUERY, (*intent, action)).fetchone() == (
            intent[14],
            intent[15],
            "STAGED",
            2,
        )
        c.commit()
        assert c.execute(QUERY, (*intent, action)).fetchone() == (
            intent[14],
            intent[15],
            "REPLAY",
            2,
        )
        c.commit()
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            c.execute(READ, intent[:14])
    with w["engine"].connect() as c:
        state = "DISABLED" if action == "DISABLE_PRINCIPAL" else "ACTIVE"
        assert c.execute(
            text(
                "SELECT account_state,principal_security_epoch,row_version,audit_id "
                "FROM sbam.global_principals WHERE principal_id=:id"
            ),
            {"id": intent[6]},
        ).one() == (state, 2, 2, intent[15])
        # No per-family rewrite; the principal epoch invalidates every old capture.
        assert c.execute(
            text(
                "SELECT state,family_generation FROM sbam.global_session_families "
                "WHERE family_id=:id"
            ),
            {"id": intent[7]},
        ).one() == ("ACTIVE", 1)
        assert c.execute(
            text(
                "SELECT family_id,state,operation_kind FROM sbam.global_security_operations "
                "WHERE operation_id=:id"
            ),
            {"id": intent[14]},
        ).one() == (None, "COMMITTED", action)


def test_principal_sql_pg_rollback_has_no_epoch_or_audit_effect(
    principal_world: dict[str, Any], intent: tuple[Any, ...]
) -> None:
    w = principal_world
    with _connect(w, w["names"][0]) as c:
        c.execute(QUERY, (*intent, "REVOKE_ALL"))
        c.rollback()
    with w["engine"].connect() as c:
        assert (
            c.execute(
                text(
                    "SELECT principal_security_epoch FROM sbam.global_principals "
                    "WHERE principal_id=:id"
                ),
                {"id": intent[6]},
            ).scalar_one()
            == 1
        )
        assert (
            c.execute(
                text("SELECT count(*) FROM sbam.audit_log WHERE id=:id"), {"id": intent[15]}
            ).scalar_one()
            == 0
        )


@pytest.mark.parametrize("fault", ["unknown-action", "other-subject", "other-epoch", "wrong-sid"])
def test_principal_sql_pg_refuses_unverified_or_stale_identity(
    principal_world: dict[str, Any], intent: tuple[Any, ...], fault: str
) -> None:
    values = [*intent, "REVOKE_ALL"]
    index, value = {
        "unknown-action": (18, "ADMIN_OVERRIDE"),
        "other-subject": (9, "someone-else"),
        "other-epoch": (11, 2),
        "wrong-sid": (10, "other-sid"),
    }[fault]
    values[index] = value
    with _connect(principal_world, principal_world["names"][0]) as c:
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            c.execute(QUERY, values)


@pytest.mark.parametrize("index", [1, 2])
def test_principal_sql_pg_generic_login_has_no_execute_or_raw_epoch_dml(
    principal_world: dict[str, Any], intent: tuple[Any, ...], index: int
) -> None:
    with _connect(principal_world, principal_world["names"][index]) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(QUERY, (*intent, "REVOKE_ALL"))
        c.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE sbam.global_principals SET principal_security_epoch=2")


@pytest.mark.parametrize("writer_first", [False, True])
def test_principal_sql_pg_epoch_change_and_current_guard_serialize(
    principal_world: dict[str, Any], intent: tuple[Any, ...], writer_first: bool
) -> None:
    w = principal_world
    with _connect(w, w["names"][0]) as first, _connect(w, w["names"][0]) as second:
        first.execute(
            QUERY if writer_first else READ,
            (*intent, "REVOKE_ALL") if writer_first else intent[:14],
        )
        executor = ThreadPoolExecutor(max_workers=1)

        def compete() -> str:
            try:
                second.execute(
                    READ if writer_first else QUERY,
                    intent[:14] if writer_first else (*intent, "REVOKE_ALL"),
                )
                second.commit()
                return "COMMITTED"
            except psycopg.errors.InvalidAuthorizationSpecification:
                second.rollback()
                return "DENIED"

        future = executor.submit(compete)
        try:
            deadline = time.monotonic() + 4
            waiting = False
            while time.monotonic() < deadline:
                with w["engine"].connect() as observer:
                    waiting = observer.execute(
                        text(
                            "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                            "WHERE pid=:pid AND wait_event_type='Lock')"
                        ),
                        {"pid": second.info.backend_pid},
                    ).scalar_one()
                if waiting:
                    break
                time.sleep(0.01)
            assert waiting and not future.done()
            first.commit()
            assert future.result(timeout=4) == ("DENIED" if writer_first else "COMMITTED")
        finally:
            first.rollback()
            executor.shutdown(wait=True)


def test_principal_sql_pg_epoch_invalidates_capture_from_another_tenant_credential(
    principal_world: dict[str, Any], intent: tuple[Any, ...]
) -> None:
    from datetime import UTC, datetime, timedelta
    from uuid import UUID, uuid4

    from sbam_api.tenancy.principal_registry import register_principal
    from sbam_api.tenancy.principal_sessions import PrincipalBinding, PrincipalPurpose

    w = principal_world
    tenant, role, sibling = UUID(int=72), w["names"][4], uuid4()
    with w["engine"].begin() as c:
        oid = c.execute(
            text("SELECT oid FROM pg_roles WHERE rolname=:name"), {"name": role}
        ).scalar_one()
        register_principal(
            c,
            PrincipalBinding(tenant, role, w["url"].database, 7, PrincipalPurpose.COMMAND),
            role_oid=oid,
            valid_until=datetime.now(UTC) + timedelta(hours=1),
            operation_id=uuid4(),
        )
        c.exec_driver_sql(
            sql.SQL("GRANT EXECUTE ON FUNCTION " + IDENTITY_SIGNATURE + " TO {}")
            .format(sql.Identifier(role))
            .as_string()
        )
        audit = c.execute(
            text("SELECT audit_id FROM sbam.global_session_families WHERE family_id=:id"),
            {"id": intent[7]},
        ).scalar_one()
        c.exec_driver_sql(
            "INSERT INTO sbam.global_session_families(family_id,issuer_id,subject,"
            "principal_id,keycloak_sid,family_generation,state,first_observed_at,"
            "retain_until,audit_id,row_version) VALUES(%s,%s,'subject',%s,'sibling-sid',"
            "1,'ACTIVE',clock_timestamp(),clock_timestamp()+interval '1 day',%s,1)",
            (sibling, intent[5], intent[6], audit),
        )
    capture = list(intent[:14])
    capture[:5] = [tenant, 7, role, oid, w["url"].database]
    capture[7], capture[10] = sibling, "sibling-sid"
    with _connect(w, role) as other:
        assert other.execute(READ, capture).fetchone() is not None
        other.rollback()
        with _connect(w, w["names"][0]) as actor:
            actor.execute(QUERY, (*intent, "REVOKE_ALL"))
            actor.commit()
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            other.execute(READ, capture)
