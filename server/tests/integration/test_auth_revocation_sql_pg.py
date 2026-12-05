"""Restricted LOGIN, real central models/triggers; synthetic verified-human service only."""

import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sbam_api.audit.models import AuditLog
from sbam_api.db.auth_identity_sql import IDENTITY_SIGNATURE, identity_ddl
from sbam_api.db.auth_revocation_sql import REVOCATION_SIGNATURE, revocation_ddl
from sbam_api.db.central_security import central_security_ddl
from sbam_api.identity.central_models import (
    GlobalPrincipal,
    GlobalSecurityOperation,
    GlobalSessionFamily,
    IdentityIssuer,
    PrincipalIdentity,
    TenantPrincipalBinding,
)
from sqlalchemy import Column, MetaData, Table, UniqueConstraint, Uuid, text

from . import test_auth_command_credential_pg as credential_fixture
from .test_auth_command_credential_pg import _args, _connect

_stack_up = credential_fixture._stack_up
credential_world = credential_fixture.credential_world
pytestmark = pytest.mark.integration
QUERY = (
    "SELECT * FROM bam_auth.revoke_family_v1(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
)


@pytest.fixture(scope="module")
def revoke_world(credential_world: dict[str, Any]) -> Iterator[dict[str, Any]]:
    w = credential_world
    metadata = MetaData(schema="sbam")
    Table("tenants", metadata, Column("id", Uuid, primary_key=True))
    Table(
        "users",
        metadata,
        Column("id", Uuid, primary_key=True),
        Column("tenant_id", Uuid),
        UniqueConstraint("tenant_id", "id"),
    )
    for model in (
        AuditLog,
        IdentityIssuer,
        GlobalPrincipal,
        PrincipalIdentity,
        TenantPrincipalBinding,
        GlobalSessionFamily,
        GlobalSecurityOperation,
    ):
        cast(Table, model.__table__).to_metadata(metadata)
    with w["engine"].begin() as c:
        c.exec_driver_sql("CREATE SCHEMA sbam")
        metadata.create_all(c)
        for statement in central_security_ddl():
            c.exec_driver_sql(statement, execution_options={"no_parameters": True})
        for statement in (*identity_ddl(), *revocation_ddl()):
            c.exec_driver_sql(statement, execution_options={"no_parameters": True})
        c.exec_driver_sql(
            sql.SQL("GRANT EXECUTE ON FUNCTION " + REVOCATION_SIGNATURE + " TO {}")
            .format(sql.Identifier(w["names"][0]))
            .as_string()
        )
        c.exec_driver_sql(
            sql.SQL("GRANT EXECUTE ON FUNCTION " + IDENTITY_SIGNATURE + " TO {}")
            .format(sql.Identifier(w["names"][0]))
            .as_string()
        )
    yield w


@pytest.fixture
def intent(revoke_world: dict[str, Any]) -> tuple[Any, ...]:
    issuer, principal, family, audit = (uuid4() for _ in range(4))
    now = datetime.now(UTC)
    issuer_uri = "https://issuer.example/" + issuer.hex
    with revoke_world["engine"].begin() as c:
        c.execute(
            text(
                "INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,"
                "correlation_id) VALUES(:id,'SYSTEM','fixture','fixture','fixture')"
            ),
            {"id": audit},
        )
        for statement, values in (
            (
                "INSERT INTO sbam.identity_issuers(issuer_id,issuer_uri,config_version,"
                "client_policy_ref,lifecycle,audit_id,row_version) VALUES(%s,%s,1,'fixture',"
                "'ACTIVE',%s,1)",
                (issuer, issuer_uri, audit),
            ),
            (
                "INSERT INTO sbam.global_principals(principal_id,account_state,"
                "principal_security_epoch,audit_id,row_version) VALUES(%s,'ACTIVE',1,%s,1)",
                (principal, audit),
            ),
            (
                "INSERT INTO sbam.principal_identities(issuer_id,subject,principal_id,"
                "binding_state,verified_at,evidence_ref,audit_id,row_version) "
                "VALUES(%s,'subject',%s,'ACTIVE',%s,'fixture',%s,1)",
                (issuer, principal, now, audit),
            ),
            (
                "INSERT INTO sbam.global_session_families(family_id,issuer_id,subject,"
                "principal_id,keycloak_sid,family_generation,state,first_observed_at,"
                "retain_until,audit_id,row_version) VALUES(%s,%s,'subject',%s,'sid',1,"
                "'ACTIVE',%s,%s,%s,1)",
                (family, issuer, principal, now, now + timedelta(days=1), audit),
            ),
        ):
            c.exec_driver_sql(statement, values)
    return (
        *_args(revoke_world),
        issuer,
        principal,
        family,
        issuer_uri,
        "subject",
        "sid",
        1,
        1,
        now + timedelta(seconds=30),
        uuid4(),
        uuid4(),
        "revoke-" + uuid4().hex,
        now + timedelta(days=2),
    )


def test_revoke_family_pg_atomic_replay_and_no_reopen(
    revoke_world: dict[str, Any], intent: tuple[Any, ...]
) -> None:
    w = revoke_world
    with _connect(w, w["names"][0]) as c:
        assert c.execute(QUERY, intent).fetchone() == (intent[14], intent[15], "STAGED", 2)
        c.commit()
        c.execute("SET LOCAL timezone='Pacific/Auckland'")
        assert c.execute(QUERY, intent).fetchone() == (intent[14], intent[15], "REPLAY", 2)
        c.commit()
    with w["engine"].connect() as c:
        assert c.execute(
            text(
                "SELECT state,family_generation,row_version,audit_id "
                "FROM sbam.global_session_families WHERE family_id=:id"
            ),
            {"id": intent[7]},
        ).one() == ("REVOKED", 2, 2, intent[15])
        assert (
            c.execute(
                text(
                    "SELECT count(*) FROM sbam.global_security_operations " "WHERE principal_id=:id"
                ),
                {"id": intent[6]},
            ).scalar_one()
            == 1
        )
        assert c.execute(
            text("SELECT actor_id,action,entity_id FROM sbam.audit_log WHERE id=:id"),
            {"id": intent[15]},
        ).one() == (str(intent[6]), "revoke_session_family", str(intent[7]))


def test_revoke_family_pg_rollback_removes_all_effects(
    revoke_world: dict[str, Any], intent: tuple[Any, ...]
) -> None:
    w = revoke_world
    with _connect(w, w["names"][0]) as c:
        c.execute(QUERY, intent)
        c.rollback()
    with w["engine"].connect() as c:
        assert c.execute(
            text(
                "SELECT state,family_generation FROM sbam.global_session_families "
                "WHERE family_id=:id"
            ),
            {"id": intent[7]},
        ).one() == ("ACTIVE", 1)
        assert (
            c.execute(
                text("SELECT count(*) FROM sbam.audit_log WHERE id=:id"), {"id": intent[15]}
            ).scalar_one()
            == 0
        )
        assert (
            c.execute(
                text(
                    "SELECT count(*) FROM sbam.global_security_operations " "WHERE operation_id=:id"
                ),
                {"id": intent[14]},
            ).scalar_one()
            == 0
        )


@pytest.mark.parametrize(
    "fault", ["sid", "epoch", "generation", "permit", "retention", "request", "audit"]
)
def test_revoke_family_pg_bad_identity_or_input_refuses(
    revoke_world: dict[str, Any], intent: tuple[Any, ...], fault: str
) -> None:
    values = list(intent)
    changes = {
        "sid": (10, "other"),
        "epoch": (11, 2),
        "generation": (12, 2),
        "permit": (13, datetime.now(UTC) - timedelta(seconds=1)),
        "retention": (17, datetime.now(UTC) - timedelta(seconds=1)),
        "request": (16, ""),
        "audit": (15, None),
    }
    index, value = changes[fault]
    values[index] = value
    with _connect(revoke_world, revoke_world["names"][0]) as c:
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            c.execute(QUERY, values)


@pytest.mark.parametrize("index", [1, 2])
def test_revoke_family_pg_generic_callers_have_neither_execute_nor_raw_dml(
    revoke_world: dict[str, Any], intent: tuple[Any, ...], index: int
) -> None:
    with _connect(revoke_world, revoke_world["names"][index]) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(QUERY, intent)
        c.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE sbam.global_session_families SET state='REVOKED'")


def test_revoke_family_pg_changed_replay_intent_refuses(
    revoke_world: dict[str, Any], intent: tuple[Any, ...]
) -> None:
    with _connect(revoke_world, revoke_world["names"][0]) as c:
        c.execute(QUERY, intent)
        c.commit()
        values = list(intent)
        values[17] += timedelta(seconds=1)
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            c.execute(QUERY, values)


@pytest.mark.parametrize("revoke_first", [False, True])
def test_revoke_family_pg_business_guard_and_revoke_serialize(
    revoke_world: dict[str, Any], intent: tuple[Any, ...], revoke_first: bool
) -> None:
    w = revoke_world
    read_query = (
        "SELECT * FROM bam_auth.lock_identity_v1(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
    )
    with _connect(w, w["names"][0]) as first, _connect(w, w["names"][0]) as second:
        first.execute(
            QUERY if revoke_first else read_query, intent if revoke_first else intent[:14]
        )
        executor = ThreadPoolExecutor(max_workers=1)

        def competing() -> str:
            try:
                second.execute(
                    read_query if revoke_first else QUERY, intent[:14] if revoke_first else intent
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
            assert future.result(timeout=4) == ("DENIED" if revoke_first else "COMMITTED")
        finally:
            first.rollback()
            executor.shutdown(wait=True)


def test_revoke_family_pg_permit_expiry_while_waiting_leaves_no_effect(
    revoke_world: dict[str, Any], intent: tuple[Any, ...]
) -> None:
    w = revoke_world
    values = list(intent)
    values[13] = datetime.now(UTC) + timedelta(seconds=0.4)
    with w["engine"].connect() as holder, _connect(w, w["names"][0]) as caller:
        holder.execute(
            text("SELECT 1 FROM sbam.global_principals WHERE principal_id=:id FOR SHARE"),
            {"id": intent[6]},
        )
        executor = ThreadPoolExecutor(max_workers=1)

        def run() -> str:
            try:
                caller.execute(QUERY, values)
                return "UNEXPECTED"
            except psycopg.errors.InvalidAuthorizationSpecification as error:
                caller.rollback()
                return str(error.sqlstate)

        future = executor.submit(run)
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
                        {"pid": caller.info.backend_pid},
                    ).scalar_one()
                if waiting:
                    break
                time.sleep(0.01)
            assert waiting
            while datetime.now(UTC) <= values[13]:
                time.sleep(0.01)
            holder.rollback()
            assert future.result(timeout=4) == "28000"
        finally:
            holder.rollback()
            executor.shutdown(wait=True)
    with w["engine"].connect() as c:
        assert (
            c.execute(
                text("SELECT state FROM sbam.global_session_families WHERE family_id=:id"),
                {"id": intent[7]},
            ).scalar_one()
            == "ACTIVE"
        )


def test_revoke_family_pg_audit_collision_is_redacted_and_atomic(
    revoke_world: dict[str, Any], intent: tuple[Any, ...]
) -> None:
    values = list(intent)
    with revoke_world["engine"].connect() as c:
        values[15] = c.execute(
            text("SELECT audit_id FROM sbam.identity_issuers WHERE issuer_id=:id"),
            {"id": intent[5]},
        ).scalar_one()
    with _connect(revoke_world, revoke_world["names"][0]) as c:
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification) as caught:
            c.execute(QUERY, values)
        assert caught.value.diag.message_primary == "authentication identity authority unavailable"
        assert caught.value.diag.message_detail is None


def test_revoke_family_pg_deadline_during_mutation_rolls_back_audit_and_tombstone(
    revoke_world: dict[str, Any], intent: tuple[Any, ...]
) -> None:
    w = revoke_world
    with w["engine"].begin() as c:
        c.exec_driver_sql(
            "CREATE FUNCTION sbam.delay_revoke_audit() RETURNS trigger LANGUAGE "
            "plpgsql AS $$ BEGIN PERFORM pg_sleep(0.3); RETURN NEW; END $$"
        )
        c.exec_driver_sql(
            "CREATE TRIGGER delay_revoke_audit AFTER INSERT ON sbam.audit_log "
            "FOR EACH ROW EXECUTE FUNCTION sbam.delay_revoke_audit()"
        )
    values = list(intent)
    values[13] = datetime.now(UTC) + timedelta(seconds=0.2)
    try:
        with _connect(w, w["names"][0]) as c:
            with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
                c.execute(QUERY, values)
        with w["engine"].connect() as c:
            assert (
                c.execute(
                    text("SELECT state FROM sbam.global_session_families WHERE family_id=:id"),
                    {"id": intent[7]},
                ).scalar_one()
                == "ACTIVE"
            )
            assert (
                c.execute(
                    text("SELECT count(*) FROM sbam.audit_log WHERE id=:id"), {"id": intent[15]}
                ).scalar_one()
                == 0
            )
            assert (
                c.execute(
                    text(
                        "SELECT count(*) FROM sbam.global_security_operations "
                        "WHERE operation_id=:id"
                    ),
                    {"id": intent[14]},
                ).scalar_one()
                == 0
            )
    finally:
        with w["engine"].begin() as c:
            c.exec_driver_sql("DROP TRIGGER delay_revoke_audit ON sbam.audit_log")
            c.exec_driver_sql("DROP FUNCTION sbam.delay_revoke_audit()")


def test_revoke_family_pg_caught_constraint_releases_function_locks_and_effects(
    revoke_world: dict[str, Any], intent: tuple[Any, ...]
) -> None:
    w = revoke_world
    values = list(intent)
    with w["engine"].connect() as observer:
        values[15] = observer.execute(
            text("SELECT audit_id FROM sbam.identity_issuers WHERE issuer_id=:id"),
            {"id": intent[5]},
        ).scalar_one()
    with _connect(w, w["names"][0]) as caller:
        caller.execute("SAVEPOINT attempted_revoke")
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            caller.execute(QUERY, values)
        caller.execute("ROLLBACK TO SAVEPOINT attempted_revoke")
        # Keep the outer caller root OPEN: the failed function must not retain R0 locks.
        with w["engine"].begin() as observer:
            observer.execute(
                text(
                    "SELECT 1 FROM sbam.global_principals WHERE principal_id=:id FOR UPDATE NOWAIT"
                ),
                {"id": intent[6]},
            )
            observer.execute(
                text(
                    "SELECT 1 FROM sbam.global_session_families "
                    "WHERE family_id=:id FOR UPDATE NOWAIT"
                ),
                {"id": intent[7]},
            )
            assert (
                observer.execute(
                    text("SELECT state FROM sbam.global_session_families WHERE family_id=:id"),
                    {"id": intent[7]},
                ).scalar_one()
                == "ACTIVE"
            )
            assert (
                observer.execute(
                    text(
                        "SELECT count(*) FROM sbam.global_security_operations "
                        "WHERE operation_id=:id"
                    ),
                    {"id": intent[14]},
                ).scalar_one()
                == 0
            )
        assert caller.execute("SELECT 1").fetchone() == (1,)
        caller.rollback()
