"""Owner-only SQL read admission with minimal parent scope; not HTTP/IdP acceptance."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sbam_api.db.auth_admission_sql import ADMISSION_SIGNATURE, admission_ddl
from sbam_api.identity.session_models import (
    CustomerAdmission,
    CustomerSecurityEpoch,
    CustomerSessionLease,
    CustomerSessionOperation,
)
from sqlalchemy import (
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    Uuid,
    text,
)

from . import test_auth_principal_sql_pg as principal_fixture
from .test_auth_command_credential_pg import _connect

_stack_up = principal_fixture._stack_up
credential_world = principal_fixture.credential_world
revoke_world = principal_fixture.revoke_world
principal_world = principal_fixture.principal_world
intent = principal_fixture.intent
pytestmark = pytest.mark.integration
QUERY = (
    "SELECT * FROM bam_auth.admit_session_v1("
    "%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
)


@pytest.fixture(scope="module")
def admission_world(principal_world: dict[str, Any]) -> Iterator[dict[str, Any]]:
    w = principal_world
    with w["engine"].begin() as c:
        c.exec_driver_sql(
            "ALTER TABLE sbam.tenants ADD status text DEFAULT 'ACTIVE', "
            "ADD row_version integer DEFAULT 1"
        )
        c.exec_driver_sql(
            "ALTER TABLE sbam.users ADD status text DEFAULT 'ACTIVE', "
            "ADD keycloak_sub text,ADD portal_roles text[],ADD deleted_at timestamptz,"
            "ADD row_version integer DEFAULT 1"
        )
        metadata = MetaData(schema="sbam")
        metadata.reflect(bind=c)
        Table(
            "projects",
            metadata,
            Column("id", Uuid, primary_key=True),
            Column("tenant_id", Uuid),
            Column("status", String),
            Column("deleted_at", DateTime(timezone=True)),
            Column("row_version", Integer),
            UniqueConstraint("tenant_id", "id"),
        )
        Table(
            "project_members",
            metadata,
            Column("id", Uuid, primary_key=True),
            Column("tenant_id", Uuid),
            Column("project_id", Uuid),
            Column("user_id", Uuid),
            Column("role", String),
            Column("deleted_at", DateTime(timezone=True)),
            Column("row_version", Integer),
        )
        for model in (
            CustomerSecurityEpoch,
            CustomerAdmission,
            CustomerSessionLease,
            CustomerSessionOperation,
        ):
            cast(Table, model.__table__).to_metadata(metadata)
        metadata.create_all(c)
        for statement in admission_ddl():
            c.exec_driver_sql(statement, execution_options={"no_parameters": True})
        c.exec_driver_sql(
            sql.SQL("GRANT EXECUTE ON FUNCTION " + ADMISSION_SIGNATURE + " TO {}")
            .format(sql.Identifier(w["names"][0]))
            .as_string()
        )
    w["tables"] = {t.name: t for t in metadata.tables.values()}
    yield w


@pytest.fixture
def read_intent(admission_world: dict[str, Any], intent: tuple[Any, ...]) -> tuple[Any, ...]:
    w = admission_world
    actor, admission, lease = uuid4(), uuid4(), uuid4()
    now = datetime.now(UTC)
    with w["engine"].begin() as c:
        c.exec_driver_sql(
            "INSERT INTO sbam.tenants(id) VALUES(%s) ON CONFLICT DO NOTHING", (intent[0],)
        )
        c.exec_driver_sql(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles) "
            "VALUES(%s,%s,'subject',ARRAY['sbam-fde'])",
            (actor, intent[0]),
        )
        audit = c.execute(
            text("SELECT audit_id FROM sbam.global_session_families WHERE family_id=:id"),
            {"id": intent[7]},
        ).scalar_one()
        c.exec_driver_sql(
            "INSERT INTO sbam.tenant_principal_bindings(tenant_id,user_id,principal_id,"
            "binding_state,binding_revision,evidence_ref,audit_id,row_version) "
            "VALUES(%s,%s,%s,'ACTIVE',1,'fixture',%s,1)",
            (intent[0], actor, intent[6], audit),
        )
        c.execute(
            w["tables"]["customer_security_epochs"].insert(),
            {
                "id": uuid4(),
                "tenant_id": intent[0],
                "actor_id": actor,
                "security_epoch": 1,
                "row_version": 1,
            },
        )
        c.execute(
            w["tables"]["customer_session_admissions"].insert(),
            {
                "id": admission,
                "tenant_id": intent[0],
                "actor_id": actor,
                "principal_id": intent[6],
                "issuer_id": intent[5],
                "family_id": intent[7],
                "principal_security_epoch": 1,
                "family_generation": 1,
                "tenant_binding_revision": 1,
                "issuer": intent[8],
                "subject": intent[9],
                "keycloak_sid": intent[10],
                "auth_generation": 1,
                "latest_full_auth_at": now - timedelta(seconds=10),
                "revoked": False,
                "deny_until": now + timedelta(days=2),
                "row_version": 1,
            },
        )
        c.execute(
            w["tables"]["customer_session_leases"].insert(),
            {
                "id": lease,
                "tenant_id": intent[0],
                "actor_id": actor,
                "admission_id": admission,
                "project_id": None,
                "context_key": "tenant",
                "client_id": "web",
                "auth_generation": 1,
                "grant_epoch": 1,
                "recovery_generation": 1,
                "deployment_id": "fixture",
                "initial_auth_at": now - timedelta(seconds=10),
                "created_at": now - timedelta(seconds=8),
                "last_interactive_at": now - timedelta(seconds=5),
                "observed_at": now,
                "idle_seconds": 1800,
                "absolute_seconds": 43200,
                "token_seconds": 300,
                "step_up_seconds": 300,
                "revoked": False,
                "row_version": 1,
            },
        )
    return (
        *intent[:14],
        actor,
        None,
        lease,
        "web",
        1,
        1,
        "fixture",
        1,
        "sbam-fde",
        ["sbam-fde"],
        uuid4(),
        uuid4(),
        now + timedelta(days=3),
        now + timedelta(minutes=2),
        1,
    )


def test_read_sql_pg_committed_read_does_not_touch_activity_and_replay_is_not_allow(
    admission_world: dict[str, Any], read_intent: tuple[Any, ...]
) -> None:
    w, args = admission_world, read_intent
    with w["engine"].connect() as c:
        original = c.execute(
            text(
                "SELECT last_interactive_at,initial_auth_at FROM sbam.customer_session_leases "
                "WHERE id=:id"
            ),
            {"id": args[16]},
        ).one()
    with _connect(w, w["names"][0]) as c:
        result = c.execute(QUERY, args).fetchone()
        assert result is not None and result[:3] == ("allow", "allowed", 2)
        assert result[4] == c.info.backend_pid
        c.commit()
        replay = c.execute(QUERY, args).fetchone()
        assert replay is not None and replay[0] == "replay"
        c.commit()
    with w["engine"].connect() as c:
        assert (
            c.execute(
                text(
                    "SELECT last_interactive_at,initial_auth_at FROM sbam.customer_session_leases "
                    "WHERE id=:id"
                ),
                {"id": args[16]},
            ).one()
            == original
        )
        assert (
            c.execute(
                text("SELECT row_version FROM sbam.customer_session_leases WHERE id=:id"),
                {"id": args[16]},
            ).scalar_one()
            == 2
        )


def test_read_sql_pg_unknown_lease_denies_without_enrollment(
    admission_world: dict[str, Any], read_intent: tuple[Any, ...]
) -> None:
    args = list(read_intent)
    args[16] = uuid4()
    with _connect(admission_world, admission_world["names"][0]) as c:
        row = c.execute(QUERY, args).fetchone()
        assert row is not None and row[:3] == ("deny", "unknown_session", None)
        c.commit()
    with admission_world["engine"].connect() as c:
        assert (
            c.execute(
                text("SELECT count(*) FROM sbam.customer_session_leases WHERE id=:id"),
                {"id": args[16]},
            ).scalar_one()
            == 0
        )


@pytest.mark.parametrize("index", [1, 2])
def test_read_sql_pg_generic_login_has_no_execute_or_raw_security_access(
    admission_world: dict[str, Any], read_intent: tuple[Any, ...], index: int
) -> None:
    with _connect(admission_world, admission_world["names"][index]) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute(QUERY, read_intent)
        c.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("SELECT * FROM sbam.customer_session_leases")


@pytest.mark.parametrize(
    "fault", ["grant", "client", "recovery", "expired-source", "missing-role", "low-assurance"]
)
def test_read_sql_pg_wrong_binding_cannot_allow(
    admission_world: dict[str, Any], read_intent: tuple[Any, ...], fault: str
) -> None:
    args = list(read_intent)
    index, value = {
        "grant": (19, 2),
        "client": (17, "other"),
        "recovery": (21, 2),
        "expired-source": (27, datetime.now(UTC) - timedelta(seconds=1)),
        "missing-role": (23, [None]),
        "low-assurance": (28, 0),
    }[fault]
    args[index] = value
    with _connect(admission_world, admission_world["names"][0]) as c:
        if fault in {"client", "recovery"}:
            row = c.execute(QUERY, args).fetchone()
            assert row is not None and row[0] == "deny"
            c.commit()
        else:
            with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
                c.execute(QUERY, args)


def test_read_sql_pg_idle_expiry_is_terminal_and_durable(
    admission_world: dict[str, Any], read_intent: tuple[Any, ...]
) -> None:
    w, args = admission_world, read_intent
    with w["engine"].begin() as c:
        c.execute(
            text(
                "UPDATE sbam.customer_session_leases "
                "SET initial_auth_at=clock_timestamp()-interval '2000 seconds',"
                "created_at=clock_timestamp()-interval '1999 seconds',"
                "last_interactive_at=clock_timestamp()-interval '1900 seconds' WHERE id=:id"
            ),
            {"id": args[16]},
        )
    with _connect(w, w["names"][0]) as c:
        row = c.execute(QUERY, args).fetchone()
        assert row is not None and row[:2] == ("deny", "idle_expired")
        c.commit()
    with w["engine"].connect() as c:
        assert c.execute(
            text("SELECT revoked,terminal_reason FROM sbam.customer_session_leases WHERE id=:id"),
            {"id": args[16]},
        ).one() == (True, "idle_expired")


@pytest.mark.parametrize(
    "escape",
    [
        "commit",
        "rollback",
        "physical-root",
        "raw-root",
        "other-session",
        "wrong-context",
        "clock",
        "expired",
        "cancel",
    ],
)
def test_read_sql_pg_gateway_receipt_cannot_escape_its_root(
    admission_world: dict[str, Any], read_intent: tuple[Any, ...], escape: str
) -> None:
    from types import SimpleNamespace

    from sbam_api.core.auth import CurrentUser
    from sbam_api.identity.repositories.central import CentralCapture
    from sbam_api.identity.repositories.sql_read_repository import (
        SqlReadAdmissionStage,
        SqlReadAdmissionUnavailableError,
    )
    from sbam_api.identity.session_policy import Activity, Binding, SessionRole
    from sbam_api.identity.session_transactions import (
        CustomerContext,
        Operation,
        RecoveryPermit,
        Request,
    )
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import NullPool

    w, a = admission_world, read_intent
    engine = create_engine(w["url"].set(username=w["names"][0]), poolclass=NullPool)
    context = CustomerContext(str(a[14]), str(a[0]))
    binding = Binding(a[8], a[9], a[10], str(a[16]), a[17], str(a[0]), a[19])
    clock_value = [datetime.now(UTC)]
    cancel = [False]

    def read_clock() -> datetime:
        if cancel[0]:
            raise KeyboardInterrupt()
        return clock_value[0]

    with Session(engine) as session:
        session.begin()
        c = session.connection()
        row = c.execute(
            text("SELECT * FROM bam_auth.assert_credential_v1(:t,:g,:l,:o,:d)"),
            dict(zip(("t", "g", "l", "o", "d"), a[:5], strict=True)),
        ).one()
        receipt = SimpleNamespace(
            binding=w["bindings"][0],
            role_oid=row[0],
            backend_pid=row[6],
            transaction_id=str(row[7]),
            binding_valid_until=row[9],
        )
        root = session.get_transaction()

        def held(current: Session, scope: CustomerContext) -> Any:
            if current is not session or scope != context or session.get_transaction() is not root:
                raise RuntimeError("synthetic private root detail")
            return receipt

        user = CurrentUser(
            a[14],
            a[9],
            a[0],
            frozenset({"sbam-fde"}),
            session_id=a[10],
            client_id=a[17],
            acr="1",
            auth_time=int(clock_value[0].timestamp()),
            email="fixture@example.com",
            email_verified=True,
        )

        def verified(current: CurrentUser, scoped: Binding, until: datetime) -> None:
            # Synthetic verifier assertion ONLY. Not proof of JWT/nonce/PKCE behavior.
            assert current is user and scoped == binding and until == a[27]

        staged = SqlReadAdmissionStage(
            session,
            request=Request(str(a[24]), context, binding, Operation.EVALUATE, Activity.BACKGROUND),
            user=user,
            capture=CentralCapture(a[5], a[6], a[7], a[11], a[12]),
            permit=RecoveryPermit(context, a[20], a[21], a[13]),
            tenant_binding_revision=a[18],
            required_role=SessionRole.FDE,
            source_until=a[27],
            audit_id=a[25],
            retain_until=a[26],
            credential_receipt=held,
            assert_verified_ingress=verified,
            clock=read_clock,
        )
        staged.assert_read_held(session, context)
        assert staged.outcome == "allow"
        target, scope = session, context
        if escape == "commit":
            session.commit()
        elif escape == "rollback":
            session.rollback()
        elif escape == "physical-root":
            c.commit()
            c.begin()
        elif escape == "raw-root":
            c.exec_driver_sql("COMMIT")
            c.exec_driver_sql("BEGIN")
        elif escape == "other-session":
            target = Session(engine)
        elif escape == "wrong-context":
            scope = CustomerContext(str(uuid4()), str(a[0]))
        elif escape == "expired":
            clock_value[0] += timedelta(seconds=61)
        elif escape == "cancel":
            cancel[0] = True
        else:
            clock_value[0] -= timedelta(seconds=1)
        try:
            expected_error = (
                KeyboardInterrupt if escape == "cancel" else SqlReadAdmissionUnavailableError
            )
            with pytest.raises(expected_error) as caught:
                staged.assert_read_held(target, scope)
            assert caught.value.__context__ is None
        finally:
            if target is not session:
                target.close()
            session.rollback()
    engine.dispose()


def test_read_sql_pg_signed_admin_assurance_and_cumulative_caps(
    admission_world: dict[str, Any], read_intent: tuple[Any, ...]
) -> None:
    w, original = admission_world, read_intent
    args = list(original)
    args[22], args[23] = "sbam-admin", ["sbam-fde", "sbam-admin"]
    with w["engine"].begin() as c:
        c.execute(
            text("UPDATE sbam.users SET portal_roles=ARRAY['sbam-fde','sbam-admin'] WHERE id=:id"),
            {"id": args[14]},
        )
    with _connect(w, w["names"][0]) as c:
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            c.execute(QUERY, args)  # assurance=1 is not admin assurance
        c.rollback()
        args[28] = 2
        row = c.execute(QUERY, args).fetchone()
        assert row is not None and row[0] == "allow"
        c.commit()
    with w["engine"].begin() as c:
        c.execute(
            text("UPDATE sbam.users SET portal_roles=ARRAY['sbam-fde'] WHERE id=:id"),
            {"id": args[14]},
        )
    args = list(original)
    args[24], args[25] = uuid4(), uuid4()
    with _connect(w, w["names"][0]) as c:
        row = c.execute(QUERY, args).fetchone()
        assert row is not None and row[0] == "allow"
        c.commit()
    with w["engine"].connect() as c:
        assert c.execute(
            text(
                "SELECT idle_seconds,absolute_seconds,token_seconds,step_up_seconds "
                "FROM sbam.customer_session_leases WHERE id=:id"
            ),
            {"id": args[16]},
        ).one() == (600, 28800, 120, 120)


def test_read_sql_pg_rollback_removes_audit_journal_and_lease_update(
    admission_world: dict[str, Any], read_intent: tuple[Any, ...]
) -> None:
    w, args = admission_world, read_intent
    with _connect(w, w["names"][0]) as c:
        row = c.execute(QUERY, args).fetchone()
        assert row is not None and row[0] == "allow"
        c.rollback()
    with w["engine"].connect() as c:
        assert (
            c.execute(
                text("SELECT row_version FROM sbam.customer_session_leases WHERE id=:id"),
                {"id": args[16]},
            ).scalar_one()
            == 1
        )
        assert (
            c.execute(
                text("SELECT count(*) FROM sbam.customer_session_operations WHERE id=:id"),
                {"id": args[24]},
            ).scalar_one()
            == 0
        )
        assert (
            c.execute(
                text("SELECT count(*) FROM sbam.audit_log WHERE id=:id"), {"id": args[25]}
            ).scalar_one()
            == 0
        )


@pytest.mark.parametrize("fault", ["removed-project", "duplicate-binding", "disabled-user"])
def test_read_sql_pg_live_authority_loss_denies_before_lease_touch(
    admission_world: dict[str, Any], read_intent: tuple[Any, ...], fault: str
) -> None:
    w, args = admission_world, list(read_intent)
    with w["engine"].begin() as c:
        if fault == "removed-project":
            project = uuid4()
            c.execute(
                w["tables"]["projects"].insert(),
                {"id": project, "tenant_id": args[0], "status": "ACTIVE", "row_version": 1},
            )
            args[15] = project  # no current assignment; knowing project UUID is insufficient
        elif fault == "disabled-user":
            c.execute(
                text("UPDATE sbam.users SET status='INACTIVE' WHERE id=:id"), {"id": args[14]}
            )
        else:
            actor = uuid4()
            c.exec_driver_sql(
                "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles) "
                "VALUES(%s,%s,'subject',ARRAY['sbam-fde'])",
                (actor, args[0]),
            )
            c.exec_driver_sql(
                "INSERT INTO sbam.tenant_principal_bindings(tenant_id,user_id,principal_id,"
                "binding_state,binding_revision,row_version) VALUES(%s,%s,%s,'PENDING',1,1)",
                (args[0], actor, args[6]),
            )
    with _connect(w, w["names"][0]) as c:
        with pytest.raises(psycopg.errors.InvalidAuthorizationSpecification):
            c.execute(QUERY, args)
    with w["engine"].connect() as c:
        assert (
            c.execute(
                text("SELECT row_version FROM sbam.customer_session_leases WHERE id=:id"),
                {"id": args[16]},
            ).scalar_one()
            == 1
        )
