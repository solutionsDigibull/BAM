"""R0 SQL guard against minimal synthetic parents, not canonical migration or activation."""

import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sbam_api.db.auth_identity_sql import IDENTITY_SIGNATURE, identity_ddl
from sqlalchemy import text

from . import test_auth_command_credential_pg as credential_fixture
from .test_auth_command_credential_pg import (
    _args,
    _connect,
)

_stack_up = credential_fixture._stack_up
credential_world = credential_fixture.credential_world
pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def identity_world(credential_world: dict[str, Any]) -> Iterator[dict[str, Any]]:
    w = credential_world
    with w["engine"].begin() as c:
        c.exec_driver_sql("CREATE SCHEMA sbam")
        for ddl in [
            "CREATE TABLE sbam.identity_issuers(issuer_id uuid PRIMARY KEY,iss"
            "uer_uri text,lifecycle text,retired_at timestamptz,row_version in"
            "teger)",
            "CREATE TABLE sbam.global_principals(principal_id uuid PRIMARY KEY"
            ",account_state text,principal_security_epoch bigint,row_version i"
            "nteger)",
            "CREATE TABLE sbam.principal_identities(issuer_id uuid,subject tex"
            "t,principal_id uuid,binding_state text,verified_at timestamptz,ev"
            "idence_ref text,retired_at timestamptz,row_version integer,PRIMAR"
            "Y KEY(issuer_id,subject))",
            "CREATE TABLE sbam.global_session_families(family_id uuid PRIMARY "
            "KEY,principal_id uuid,issuer_id uuid,subject text,keycloak_sid te"
            "xt,state text,family_generation bigint,first_observed_at timestam"
            "ptz,revoked_at timestamptz,row_version integer)",
        ]:
            c.exec_driver_sql(ddl)
        for statement in identity_ddl():
            c.exec_driver_sql(statement, execution_options={"no_parameters": True})
        c.exec_driver_sql(
            sql.SQL("GRANT EXECUTE ON FUNCTION " + IDENTITY_SIGNATURE + " TO {}")
            .format(sql.Identifier(w["names"][0]))
            .as_string()
        )
    yield w


@pytest.fixture
def lineage(identity_world: dict[str, Any]) -> tuple[Any, ...]:
    w = identity_world
    issuer, principal, family = uuid4(), uuid4(), uuid4()
    with w["engine"].begin() as c:
        c.exec_driver_sql(
            "INSERT INTO sbam.identity_issuers VALUES(%s,%s,'ACTIVE',NULL,1)",
            (issuer, "https://issuer.example"),
        )
        c.exec_driver_sql(
            "INSERT INTO sbam.global_principals VALUES(%s,'ACTIVE',1,1)", (principal,)
        )
        c.exec_driver_sql(
            "INSERT INTO sbam.principal_identities VALUES(%s,'subject',%s,'ACT"
            "IVE',clock_timestamp(),'proof',NULL,1)",
            (issuer, principal),
        )
        c.exec_driver_sql(
            "INSERT INTO sbam.global_session_families VALUES(%s,%s,%s,'subject"
            "','sid','ACTIVE',1,clock_timestamp(),NULL,1)",
            (family, principal, issuer),
        )
    return (issuer, principal, family, "https://issuer.example", "subject", "sid", 1, 1)


QUERY = "SELECT * FROM bam_auth.lock_identity_v1(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"


def test_identity_sql_pg_current_exact_lineage_holds_capture(
    identity_world: dict[str, Any], lineage: tuple[Any, ...]
) -> None:
    w = identity_world
    with _connect(w, w["names"][0]) as c:
        row = c.execute(
            QUERY, (*_args(w), *lineage, datetime.now(UTC) + timedelta(seconds=30))
        ).fetchone()
        assert row is not None and row[:5] == (*lineage[:3], 1, 1)
        assert row[5] == c.info.backend_pid and row[7] < row[8]


@pytest.mark.parametrize(
    "fault", ["principal", "family", "subject", "sid", "epoch", "expired-permit", "long-permit"]
)
def test_identity_sql_pg_stale_or_cross_identity_refuses(
    identity_world: dict[str, Any], lineage: tuple[Any, ...], fault: str
) -> None:
    w = identity_world
    values = list(lineage)
    if fault == "principal":
        values[1] = uuid4()
    elif fault == "family":
        values[2] = uuid4()
    elif fault == "subject":
        values[4] = "other"
    elif fault == "sid":
        values[5] = "different-sid"
    elif fault == "epoch":
        values[6] = 2
    seconds = -1 if fault == "expired-permit" else 61 if fault == "long-permit" else 30
    until = datetime.now(UTC) + timedelta(seconds=seconds)
    with _connect(w, w["names"][0]) as c:
        with pytest.raises(
            psycopg.errors.InvalidAuthorizationSpecification,
            match="authentication identity authority unavailable",
        ):
            c.execute(QUERY, (*_args(w), *values, until))


@pytest.mark.parametrize("writer_first", [False, True])
def test_identity_sql_pg_epoch_writer_and_guard_serialize(
    identity_world: dict[str, Any],
    lineage: tuple[Any, ...],
    writer_first: bool,
) -> None:
    w = identity_world
    args = (*_args(w), *lineage, datetime.now(UTC) + timedelta(seconds=30))
    with _connect(w, w["names"][0]) as guard_connection:
        observer_pid = guard_connection.info.backend_pid
        owner = w["engine"].connect()
        transaction = owner.begin()
        owner_pid = owner.execute(text("SELECT pg_backend_pid()")).scalar_one()
        if writer_first:
            owner.execute(
                text(
                    "UPDATE sbam.global_principals SET principal_security_epoch=2 "
                    "WHERE principal_id=:id"
                ),
                {"id": lineage[1]},
            )
        else:
            assert guard_connection.execute(QUERY, args).fetchone() is not None

        def competing() -> str:
            if writer_first:
                try:
                    guard_connection.execute(QUERY, args)
                except psycopg.Error as error:
                    assert (
                        error.diag.message_primary
                        == "authentication identity authority unavailable"
                    )
                    return str(error.sqlstate)
                return "UNEXPECTED_ALLOW"
            owner.execute(text("SET LOCAL statement_timeout='5000ms'"))
            owner.execute(
                text(
                    "UPDATE sbam.global_principals SET principal_security_epoch=2 "
                    "WHERE principal_id=:id"
                ),
                {"id": lineage[1]},
            )
            transaction.commit()
            return "COMMITTED"

        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(competing)
        try:
            waiting = False
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                with w["engine"].connect() as observer:
                    waiting = bool(
                        observer.execute(
                            text(
                                "SELECT EXISTS(SELECT 1 FROM pg_stat_activity WHERE pid=:pid "
                                "AND wait_event_type='Lock')"
                            ),
                            {"pid": observer_pid if writer_first else owner_pid},
                        ).scalar_one()
                    )
                if waiting:
                    break
                time.sleep(0.02)
            assert waiting and not future.done()
            if writer_first:
                transaction.commit()
                assert future.result(timeout=4) == "28000"
            else:
                guard_connection.commit()
                assert future.result(timeout=4) == "COMMITTED"
                with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
                    guard_connection.execute(QUERY, args)
        finally:
            guard_connection.rollback()
            if transaction.is_active:
                transaction.rollback()
            executor.shutdown(wait=True)
            owner.close()
