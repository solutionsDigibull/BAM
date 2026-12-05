"""R0 SQL guard against minimal synthetic parents, not canonical migration or activation."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sbam_api.db.auth_identity_sql import IDENTITY_SIGNATURE, identity_ddl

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


@pytest.mark.parametrize("fault", ["principal", "family", "subject", "epoch", "expired-permit"])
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
    elif fault == "epoch":
        values[6] = 2
    until = datetime.now(UTC) + timedelta(seconds=-1 if fault == "expired-permit" else 30)
    with _connect(w, w["names"][0]) as c:
        with pytest.raises(
            psycopg.errors.InvalidAuthorizationSpecification,
            match="authentication identity authority unavailable",
        ):
            c.execute(QUERY, (*_args(w), *values, until))
