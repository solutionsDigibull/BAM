"""Existing approved identity, synthetic verified-ceremony ingress, real SQL/ACLs."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sbam_api.db.auth_registration_sql import REGISTRATION_SIGNATURE, registration_ddl
from sqlalchemy import text

from . import test_auth_principal_sql_pg as principal_fixture
from .test_auth_command_credential_pg import _connect

_stack_up = principal_fixture._stack_up
credential_world = principal_fixture.credential_world
revoke_world = principal_fixture.revoke_world
principal_world = principal_fixture.principal_world
intent = principal_fixture.intent
pytestmark = pytest.mark.integration
QUERY = (
    "SELECT * FROM bam_auth.register_family_v1("
    "%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
)


@pytest.fixture(scope="module")
def registration_world(principal_world: dict[str, Any]) -> Iterator[dict[str, Any]]:
    w = principal_world
    with w["engine"].begin() as c:
        for statement in registration_ddl():
            c.exec_driver_sql(statement, execution_options={"no_parameters": True})
        c.exec_driver_sql(
            sql.SQL("GRANT EXECUTE ON FUNCTION " + REGISTRATION_SIGNATURE + " TO {}")
            .format(sql.Identifier(w["names"][0]))
            .as_string()
        )
    yield w


@pytest.fixture
def registration_intent(intent: tuple[Any, ...]) -> tuple[Any, ...]:
    base = list(intent[:14])
    base[7] = uuid4()
    base[10] = "sid-" + uuid4().hex
    now = datetime.now(UTC)
    return (
        *base,
        "a" * 64,
        now,
        now + timedelta(seconds=30),
        uuid4(),
        now + timedelta(days=2),
        1,
        "fixture",
    )


def test_registration_sql_pg_first_family_and_replay_are_atomic(
    registration_world: dict[str, Any], registration_intent: tuple[Any, ...]
) -> None:
    w, args = registration_world, registration_intent
    with _connect(w, w["names"][0]) as c:
        assert c.execute(QUERY, args).fetchone() == (args[7], args[17], "STAGED", 1)
        c.commit()
        assert c.execute(QUERY, args).fetchone() == (args[7], args[17], "REPLAY", 1)
        c.commit()
    with w["engine"].connect() as c:
        assert c.execute(
            text(
                "SELECT principal_id,keycloak_sid,state,family_generation,row_version "
                "FROM sbam.global_session_families WHERE family_id=:id"
            ),
            {"id": args[7]},
        ).one() == (args[6], args[10], "ACTIVE", 1, 1)
        assert c.execute(
            text("SELECT actor_id,action FROM sbam.audit_log WHERE id=:id"), {"id": args[17]}
        ).one() == (str(args[6]), "register_session_family")


def test_registration_sql_pg_rollback_removes_family_and_audit(
    registration_world: dict[str, Any], registration_intent: tuple[Any, ...]
) -> None:
    w, args = registration_world, registration_intent
    with _connect(w, w["names"][0]) as c:
        c.execute(QUERY, args)
        c.rollback()
    with w["engine"].connect() as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM sbam.global_session_families WHERE family_id=:id"),
                {"id": args[7]},
            ).scalar_one()
            == 0
        )
        assert (
            c.execute(
                text("SELECT count(*) FROM sbam.audit_log WHERE id=:id"), {"id": args[17]}
            ).scalar_one()
            == 0
        )


@pytest.mark.parametrize(
    "fault",
    [
        "subject",
        "config",
        "policy",
        "proof-expiry",
        "old-auth",
        "future-auth",
        "digest",
        "epoch",
        "generation",
    ],
)
def test_registration_sql_pg_stale_or_wrong_proof_cannot_register(
    registration_world: dict[str, Any], registration_intent: tuple[Any, ...], fault: str
) -> None:
    args = list(registration_intent)
    now = datetime.now(UTC)
    index, value = {
        "subject": (9, "other"),
        "config": (19, 2),
        "policy": (20, "other"),
        "proof-expiry": (16, now - timedelta(seconds=1)),
        "old-auth": (15, now - timedelta(seconds=61)),
        "future-auth": (15, now + timedelta(seconds=30)),
        "digest": (14, "bad"),
        "epoch": (11, 2),
        "generation": (12, 2),
    }[fault]
    args[index] = value
    with _connect(registration_world, registration_world["names"][0]) as c:
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            c.execute(QUERY, args)


@pytest.mark.parametrize("index", [1, 2])
def test_registration_sql_pg_generic_login_cannot_register_or_insert(
    registration_world: dict[str, Any], registration_intent: tuple[Any, ...], index: int
) -> None:
    with _connect(registration_world, registration_world["names"][index]) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(QUERY, registration_intent)
        c.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("INSERT INTO sbam.global_session_families DEFAULT VALUES")


def test_registration_sql_pg_sid_collision_or_altered_replay_cannot_adopt(
    registration_world: dict[str, Any], registration_intent: tuple[Any, ...]
) -> None:
    w, args = registration_world, registration_intent
    with _connect(w, w["names"][0]) as c:
        c.execute(QUERY, args)
        c.commit()
        altered = list(args)
        altered[7] = uuid4()
        altered[17] = uuid4()
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification) as caught:
            c.execute(QUERY, altered)
        assert caught.value.diag.message_detail is None
        c.rollback()
        altered = list(args)
        altered[14] = "b" * 64
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            c.execute(QUERY, altered)


@pytest.mark.parametrize("registration_first", [False, True])
def test_registration_sql_pg_serializes_with_principal_revoke(
    registration_world: dict[str, Any],
    registration_intent: tuple[Any, ...],
    intent: tuple[Any, ...],
    registration_first: bool,
) -> None:
    import time
    from concurrent.futures import ThreadPoolExecutor

    from .test_auth_principal_sql_pg import QUERY as REVOKE_QUERY

    w, args = registration_world, registration_intent
    with _connect(w, w["names"][0]) as first, _connect(w, w["names"][0]) as second:
        first.execute(
            QUERY if registration_first else REVOKE_QUERY,
            args if registration_first else (*intent, "REVOKE_ALL"),
        )
        executor = ThreadPoolExecutor(max_workers=1)

        def competing() -> str:
            try:
                second.execute(
                    REVOKE_QUERY if registration_first else QUERY,
                    (*intent, "REVOKE_ALL") if registration_first else args,
                )
                second.commit()
                return "COMMITTED"
            except psycopg.errors.InvalidAuthorizationSpecification:
                second.rollback()
                return "DENIED"

        future = executor.submit(competing)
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
            assert future.result(timeout=4) == ("COMMITTED" if registration_first else "DENIED")
        finally:
            first.rollback()
            executor.shutdown(wait=True)
    with w["engine"].connect() as c:
        assert c.execute(
            text("SELECT count(*) FROM sbam.global_session_families WHERE family_id=:id"),
            {"id": args[7]},
        ).scalar_one() == (1 if registration_first else 0)
