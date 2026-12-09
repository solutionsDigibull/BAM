"""Explicitly owned PostgreSQL central-trigger proof, not whole auth/RLS acceptance.

Needs CENTRAL_AUTH_TEST_URL targeting an isolated bootstrap DB named central_auth_bootstrap
and CENTRAL_AUTH_DISPOSABLE_ACK=owned-synthetic. Never uses application/default settings.
Creates one unique test DB/role; parent tables are minimal fixture parents, not an Alembic
upgrade. The probe role deliberately receives raw fixture DML to challenge triggers; such
grants are prohibited for a production tenant runtime. No actual human-command guard here.
"""

import os
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from typing import Any, cast
from uuid import uuid4

import pytest
from sbam_api.db.central_security import CENTRAL_TABLES, SECURITY_SQLSTATE, central_security_ddl
from sbam_api.identity.central_models import (
    GlobalPrincipal,
    GlobalSecurityOperation,
    GlobalSessionFamily,
    IdentityIssuer,
    PrincipalIdentity,
    TenantPrincipalBinding,
)
from sbam_api.identity.session_models import CustomerAdmission
from sqlalchemy import (
    Column,
    Engine,
    MetaData,
    Table,
    UniqueConstraint,
    Uuid,
    create_engine,
    insert,
    text,
)
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

pytestmark = pytest.mark.integration
MODELS = (
    IdentityIssuer,
    GlobalPrincipal,
    PrincipalIdentity,
    TenantPrincipalBinding,
    GlobalSessionFamily,
    GlobalSecurityOperation,
    CustomerAdmission,
)
NOW = datetime(2026, 12, 4, tzinfo=UTC)


@pytest.fixture(scope="module", autouse=True)
def _stack_up() -> None:
    """Override only this module's unrelated HTTP/Compose preflight.

    Still requires an explicit disposable bootstrap, and database() verifies actual
    PostgreSQL connectivity and the restricted login. No stack or live fallback.
    """
    value = os.environ.get("CENTRAL_AUTH_TEST_URL")
    if not value or os.environ.get("CENTRAL_AUTH_DISPOSABLE_ACK") != "owned-synthetic":
        pytest.skip("explicit owned synthetic PostgreSQL target required")
    url = make_url(value)
    if url.get_backend_name() != "postgresql" or url.database != "central_auth_bootstrap":
        raise ValueError("owned central authority bootstrap target required")


@pytest.fixture(scope="module")
def database() -> Iterator[tuple[Engine, Engine, dict[str, Table]]]:
    value = os.environ.get("CENTRAL_AUTH_TEST_URL")
    if not value or os.environ.get("CENTRAL_AUTH_DISPOSABLE_ACK") != "owned-synthetic":
        pytest.skip("explicit owned synthetic PostgreSQL target required")
    url = make_url(value)
    if url.get_backend_name() != "postgresql" or url.database != "central_auth_bootstrap":
        raise ValueError("owned central authority bootstrap target required")
    name, role = "central_auth_" + uuid4().hex, "central_probe_" + uuid4().hex
    admin = create_engine(
        url, isolation_level="AUTOCOMMIT", poolclass=NullPool, hide_parameters=True
    )
    owner: Engine | None = None
    probe: Engine | None = None
    created_db, created_role = False, False
    try:
        with admin.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
            created_db = True
            connection.execute(
                text(
                    f'CREATE ROLE "{role}" LOGIN NOSUPERUSER NOBYPASSRLS '
                    "NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD 'synthetic-probe-only'"
                )
            )
            created_role = True
        owner = create_engine(url.set(database=name), poolclass=NullPool, hide_parameters=True)
        metadata = MetaData(schema="sbam")
        Table("audit_log", metadata, Column("id", Uuid, primary_key=True))
        Table("tenants", metadata, Column("id", Uuid, primary_key=True))
        Table(
            "users",
            metadata,
            Column("id", Uuid, primary_key=True),
            Column("tenant_id", Uuid, nullable=False),
            UniqueConstraint("tenant_id", "id"),
        )
        for model in MODELS:
            cast(Table, model.__table__).to_metadata(metadata)
        with owner.begin() as connection:
            connection.execute(text("CREATE SCHEMA sbam"))
        metadata.create_all(owner)
        with owner.begin() as connection:
            for statement in central_security_ddl():
                connection.execute(text(statement))
            connection.execute(text(f'GRANT USAGE ON SCHEMA sbam TO "{role}"'))
            for table in (*CENTRAL_TABLES, "customer_session_admissions"):
                connection.execute(
                    text(
                        f"GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE "
                        f'ON sbam."{table}" TO "{role}"'
                    )
                )
        probe = create_engine(
            url.set(
                database=name,
                username=role,
                password="synthetic-probe-only",  # noqa: S106 - disposable fixture
            ),
            poolclass=NullPool,
            hide_parameters=True,
        )
        with probe.connect() as connection:
            assert connection.scalar(text("SELECT session_user")) == role
            assert (
                connection.scalar(
                    text(
                        "SELECT NOT rolsuper AND NOT rolbypassrls AND "
                        "NOT rolcreatedb AND NOT rolcreaterole FROM pg_roles "
                        "WHERE rolname=session_user"
                    )
                )
                is True
            )
        yield (
            owner,
            probe,
            {name.removeprefix("sbam."): table for name, table in metadata.tables.items()},
        )
    finally:
        if probe is not None:
            probe.dispose()
        if owner is not None:
            owner.dispose()
        try:
            with admin.connect() as connection:
                if created_db:
                    connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
                if created_role:
                    connection.execute(text(f'DROP ROLE "{role}"'))
        finally:
            admin.dispose()


@pytest.fixture
def records(database: tuple[Engine, Engine, dict[str, Table]]) -> dict[str, Any]:
    owner, _, tables = database
    values = {
        key: uuid4()
        for key in (
            "audit",
            "next_audit",
            "issuer",
            "principal",
            "tenant",
            "user",
            "family",
            "operation",
        )
    }
    common = {"created_at": NOW, "updated_at": NOW, "row_version": 1}
    with owner.begin() as connection:
        connection.execute(
            insert(tables["audit_log"]), [{"id": values["audit"]}, {"id": values["next_audit"]}]
        )
        connection.execute(insert(tables["tenants"]), {"id": values["tenant"]})
        connection.execute(
            insert(tables["users"]), {"id": values["user"], "tenant_id": values["tenant"]}
        )
        connection.execute(
            insert(tables["identity_issuers"]),
            {
                **common,
                "issuer_id": values["issuer"],
                "issuer_uri": "https://idp.example/" + str(values["issuer"]),
                "config_version": 1,
                "client_policy_ref": "policy-v1",
                "lifecycle": "ACTIVE",
                "audit_id": values["audit"],
            },
        )
        connection.execute(
            insert(tables["global_principals"]),
            {
                **common,
                "principal_id": values["principal"],
                "account_state": "ACTIVE",
                "principal_security_epoch": 1,
                "audit_id": values["audit"],
            },
        )
        connection.execute(
            insert(tables["principal_identities"]),
            {
                **common,
                "issuer_id": values["issuer"],
                "subject": "subject",
                "principal_id": values["principal"],
                "binding_state": "ACTIVE",
                "verified_at": NOW,
                "evidence_ref": "evidence-v1",
                "audit_id": values["audit"],
            },
        )
        connection.execute(
            insert(tables["tenant_principal_bindings"]),
            {
                **common,
                "tenant_id": values["tenant"],
                "user_id": values["user"],
                "principal_id": values["principal"],
                "binding_state": "ACTIVE",
                "binding_revision": 1,
                "evidence_ref": "evidence-v1",
                "audit_id": values["audit"],
            },
        )
        connection.execute(
            insert(tables["global_session_families"]),
            {
                **common,
                "family_id": values["family"],
                "issuer_id": values["issuer"],
                "subject": "subject",
                "principal_id": values["principal"],
                "keycloak_sid": "sid",
                "family_generation": 1,
                "state": "ACTIVE",
                "first_observed_at": NOW,
                "retain_until": NOW + timedelta(hours=12),
                "audit_id": values["audit"],
            },
        )
        connection.execute(
            insert(tables["global_security_operations"]),
            {
                **common,
                "operation_id": values["operation"],
                "principal_id": values["principal"],
                "family_id": None,
                "operation_kind": "REVOKE_ALL",
                "request_key": "request",
                "intent_fingerprint": "a" * 64,
                "state": "PENDING",
                "retain_until": NOW + timedelta(hours=12),
            },
        )
    return values


def refused(probe: Engine, statement: str, records: dict[str, Any]) -> None:
    with probe.begin() as connection:
        with pytest.raises(DBAPIError) as captured:
            connection.execute(text(statement), records)
        assert getattr(captured.value.orig, "sqlstate", None) == SECURITY_SQLSTATE
        assert "security authority transition refused" in str(captured.value.orig)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE sbam.global_principals SET "
        "account_state='DISABLED',row_version=row_version+1 WHERE principal_id=:principal",
        "UPDATE sbam.global_principals SET "
        "principal_security_epoch=0,row_version=row_version+1 WHERE "
        "principal_id=:principal",
        "UPDATE sbam.global_principals SET "
        "principal_security_epoch=3,row_version=row_version+1,audit_id=:next_audit WHERE "
        "principal_id=:principal",
        "UPDATE sbam.principal_identities SET subject='other',row_version=row_version+1 "
        "WHERE issuer_id=:issuer",
        "UPDATE sbam.principal_identities SET "
        "evidence_ref='changed',row_version=row_version+1 WHERE issuer_id=:issuer",
        "UPDATE sbam.tenant_principal_bindings SET "
        "principal_id=:user,row_version=row_version+1 WHERE tenant_id=:tenant",
        "UPDATE sbam.global_session_families SET "
        "keycloak_sid='changed',row_version=row_version+1 WHERE family_id=:family",
        "UPDATE sbam.global_session_families SET "
        "retain_until=first_observed_at,row_version=row_version+1 WHERE family_id=:family",
        "UPDATE sbam.identity_issuers SET "
        "issuer_uri='https://other.example',row_version=row_version+1 WHERE "
        "issuer_id=:issuer",
        "UPDATE sbam.global_security_operations SET "
        "intent_fingerprint=repeat('c',64),row_version=row_version+1 WHERE "
        "operation_id=:operation",
    ],
)
def test_central_pg_restricted_role_cannot_rebind_or_rollback_security(
    database: tuple[Engine, Engine, dict[str, Table]],
    records: dict[str, Any],
    statement: str,
) -> None:
    refused(database[1], statement, records)


@pytest.mark.parametrize("table", CENTRAL_TABLES)
@pytest.mark.parametrize("operation", ["DELETE FROM", "TRUNCATE TABLE"])
def test_central_pg_retained_security_evidence_refuses_delete_and_truncate(
    database: tuple[Engine, Engine, dict[str, Table]],
    records: dict[str, Any],
    table: str,
    operation: str,
) -> None:
    targets = [table]
    if operation == "TRUNCATE TABLE":
        # FK admission is checked before BEFORE TRUNCATE. Include the entire exact
        # synthetic central closure so this probes our trigger, not a prior FK refusal.
        targets += [other for other in CENTRAL_TABLES if other != table]
        targets.append("customer_session_admissions")
    qualified = ", ".join(f'sbam."{target}"' for target in targets)
    refused(database[1], f"{operation} {qualified}", records)


def test_central_pg_trigger_metadata_has_no_public_definer_entry(
    database: tuple[Engine, Engine, dict[str, Table]],
) -> None:
    _, probe, _ = database
    with probe.connect() as connection:
        row = connection.execute(
            text(
                "SELECT NOT p.prosecdef, p.proconfig, "
                "has_function_privilege(current_user,p.oid,'EXECUTE') "
                "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
                "WHERE n.nspname='sbam' AND p.proname='guard_central_security'"
            )
        ).one()
        assert row[0] is True and "search_path=pg_catalog" in row[1] and row[2] is False
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                    "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='sbam' "
                    "AND NOT t.tgisinternal AND t.tgname LIKE '%_security_%'"
                )
            )
            == 12
        )


def test_central_pg_disable_reenable_never_reuses_prior_epoch(
    database: tuple[Engine, Engine, dict[str, Table]],
    records: dict[str, Any],
) -> None:
    owner, probe, _ = database
    with probe.begin() as connection:
        connection.execute(
            text(
                "UPDATE sbam.global_principals SET account_state='DISABLED', "
                "principal_security_epoch=2,row_version=2,audit_id=:next_audit WHERE "
                "principal_id=:principal"
            ),
            records,
        )
    refused(
        probe,
        "UPDATE sbam.global_principals SET account_state='ACTIVE',row_version=3 "
        "WHERE principal_id=:principal",
        records,
    )
    audit = uuid4()
    with owner.begin() as connection:
        connection.execute(text("INSERT INTO sbam.audit_log(id) VALUES (:id)"), {"id": audit})
    with probe.begin() as connection:
        connection.execute(
            text(
                "UPDATE sbam.global_principals SET account_state='ACTIVE', "
                "principal_security_epoch=3,row_version=3,audit_id=:new_audit WHERE "
                "principal_id=:principal"
            ),
            {**records, "new_audit": audit},
        )
        assert (
            connection.scalar(
                text(
                    "SELECT principal_security_epoch FROM sbam.global_principals "
                    "WHERE principal_id=:principal"
                ),
                records,
            )
            == 3
        )


def test_central_pg_terminal_family_and_journal_cannot_reopen(
    database: tuple[Engine, Engine, dict[str, Table]],
    records: dict[str, Any],
) -> None:
    _, probe, _ = database
    with probe.begin() as connection:
        connection.execute(
            text(
                "UPDATE sbam.global_session_families SET state='REVOKED', "
                "revoked_at=first_observed_at,family_generation=2,"
                "row_version=2,audit_id=:next_audit "
                "WHERE family_id=:family"
            ),
            records,
        )
        connection.execute(
            text(
                "UPDATE sbam.global_security_operations SET state='COMMITTED', "
                "result_fingerprint=repeat('b',64),row_version=2,audit_id=:next_audit "
                "WHERE operation_id=:operation"
            ),
            records,
        )
    refused(
        probe,
        "UPDATE sbam.global_session_families SET state='ACTIVE',revoked_at=NULL, "
        "family_generation=3,row_version=3 WHERE family_id=:family",
        records,
    )
    refused(
        probe,
        "UPDATE sbam.global_security_operations SET state='PENDING', "
        "result_fingerprint=NULL,audit_id=NULL,row_version=3 WHERE operation_id=:operation",
        records,
    )


def test_central_pg_current_reader_guard_blocks_revoke_then_sees_new_epoch(
    database: tuple[Engine, Engine, dict[str, Table]],
    records: dict[str, Any],
) -> None:
    owner, probe, _ = database
    entered, pids = Event(), []

    def revoke() -> None:
        with probe.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout='5s'"))
            pids.append(connection.scalar(text("SELECT pg_backend_pid()")))
            entered.set()
            connection.execute(
                text(
                    "UPDATE sbam.global_principals SET account_state='DISABLED', "
                    "principal_security_epoch=2,row_version=2,audit_id=:next_audit "
                    "WHERE principal_id=:principal"
                ),
                records,
            )

    with ThreadPoolExecutor(max_workers=1) as workers:
        with probe.begin() as guard:
            assert (
                guard.scalar(
                    text(
                        "SELECT principal_security_epoch FROM sbam.global_principals "
                        "WHERE principal_id=:principal FOR SHARE"
                    ),
                    records,
                )
                == 1
            )
            pending = workers.submit(revoke)
            assert entered.wait(3)
            deadline = time.monotonic() + 3
            blocked = False
            while time.monotonic() < deadline:
                with owner.connect() as observer:
                    blocked = bool(
                        observer.scalar(
                            text("SELECT cardinality(pg_blocking_pids(:pid))>0"), {"pid": pids[0]}
                        )
                    )
                if blocked:
                    break
                time.sleep(0.01)
            assert blocked, "revoke did not reach an actual PostgreSQL guard wait"
        pending.result(timeout=6)
    with probe.connect() as connection:
        assert (
            connection.scalar(
                text(
                    "SELECT principal_security_epoch FROM sbam.global_principals "
                    "WHERE principal_id=:principal FOR SHARE"
                ),
                records,
            )
            == 2
        )


@pytest.mark.parametrize("kind", ["issuer", "identity", "tenant_binding", "closed_principal"])
def test_central_pg_valid_audited_retirement_then_reopen_refused(
    database: tuple[Engine, Engine, dict[str, Table]],
    records: dict[str, Any],
    kind: str,
) -> None:
    _, probe, _ = database
    transitions = {
        "issuer": (
            "UPDATE sbam.identity_issuers SET lifecycle='RETIRED',retired_at=created_at,"
            "config_version=2,row_version=2,audit_id=:next_audit WHERE issuer_id=:issuer",
            "UPDATE sbam.identity_issuers SET lifecycle='ACTIVE',retired_at=NULL,"
            "config_version=3,row_version=3,audit_id=:audit WHERE issuer_id=:issuer",
        ),
        "identity": (
            "UPDATE sbam.principal_identities SET binding_state='RETIRED',retired_at=created_at,"
            "row_version=2,audit_id=:next_audit WHERE issuer_id=:issuer",
            "UPDATE sbam.principal_identities SET binding_state='ACTIVE',retired_at=NULL,"
            "row_version=3,audit_id=:audit WHERE issuer_id=:issuer",
        ),
        "tenant_binding": (
            "UPDATE sbam.tenant_principal_bindings SET binding_state='RETIRED',"
            "retired_at=created_at,binding_revision=2,row_version=2,audit_id=:next_audit "
            "WHERE tenant_id=:tenant",
            "UPDATE sbam.tenant_principal_bindings SET binding_state='ACTIVE',"
            "retired_at=NULL,binding_revision=3,row_version=3,audit_id=:audit "
            "WHERE tenant_id=:tenant",
        ),
        "closed_principal": (
            "UPDATE sbam.global_principals SET account_state='CLOSED',principal_security_epoch=2,"
            "row_version=2,audit_id=:next_audit WHERE principal_id=:principal",
            "UPDATE sbam.global_principals SET account_state='ACTIVE',principal_security_epoch=3,"
            "row_version=3,audit_id=:audit WHERE principal_id=:principal",
        ),
    }
    transition, reopen = transitions[kind]
    with probe.begin() as connection:
        connection.execute(text(transition), records)
    refused(probe, reopen, records)


def test_central_pg_metadata_revision_does_not_invent_security_epoch_change(
    database: tuple[Engine, Engine, dict[str, Table]],
    records: dict[str, Any],
) -> None:
    _, probe, _ = database
    with probe.begin() as connection:
        connection.execute(
            text("UPDATE sbam.global_principals SET row_version=2 WHERE principal_id=:principal"),
            records,
        )
        assert (
            connection.scalar(
                text(
                    "SELECT principal_security_epoch FROM sbam.global_principals "
                    "WHERE principal_id=:principal"
                ),
                records,
            )
            == 1
        )


def _admission(records: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": uuid4(),
        "tenant_id": records["tenant"],
        "actor_id": records["user"],
        "principal_id": records["principal"],
        "issuer_id": records["issuer"],
        "family_id": records["family"],
        "principal_security_epoch": 1,
        "family_generation": 1,
        "tenant_binding_revision": 1,
        "issuer": "https://idp.example/" + str(records["issuer"]),
        "subject": "subject",
        "keycloak_sid": "sid",
        "auth_generation": 1,
        "latest_full_auth_at": NOW,
        "revoked": False,
        "deny_until": NOW + timedelta(hours=12),
        "created_at": NOW,
        "updated_at": NOW,
        "row_version": 1,
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("principal_id", uuid4()),
        ("issuer_id", uuid4()),
        ("family_id", uuid4()),
        ("subject", "another-subject"),
        ("issuer", "https://different.example"),
    ],
)
def test_central_pg_admission_refuses_mixed_identity(
    database: tuple[Engine, Engine, dict[str, Table]],
    records: dict[str, Any],
    field: str,
    value: Any,
) -> None:
    owner, _, tables = database
    with pytest.raises(DBAPIError) as captured, owner.begin() as connection:
        connection.execute(
            insert(tables["customer_session_admissions"]),
            {**_admission(records), field: value},
        )
    assert getattr(captured.value.orig, "sqlstate", None) == "23503"


def test_central_pg_admission_accepts_exact_identity(
    database: tuple[Engine, Engine, dict[str, Table]], records: dict[str, Any]
) -> None:
    owner, _, tables = database
    admission = _admission(records)
    with owner.begin() as connection:
        connection.execute(insert(tables["customer_session_admissions"]), admission)
        assert (
            connection.scalar(
                text(
                    "SELECT principal_security_epoch FROM sbam.customer_session_admissions "
                    "WHERE id=:id"
                ),
                admission,
            )
            == 1
        )


def test_central_pg_revoke_advances_epoch_without_deleting_captured_admission(
    database: tuple[Engine, Engine, dict[str, Table]], records: dict[str, Any]
) -> None:
    owner, _, tables = database
    admission = _admission(records)
    with owner.begin() as connection:
        connection.execute(insert(tables["customer_session_admissions"]), admission)
    with owner.begin() as connection:
        connection.execute(
            text(
                "UPDATE sbam.global_principals SET account_state='DISABLED', "
                "principal_security_epoch=2,row_version=row_version+1,audit_id=:next_audit "
                "WHERE principal_id=:principal"
            ),
            records,
        )
    with owner.connect() as connection:
        row = connection.execute(
            text(
                "SELECT a.principal_security_epoch,p.principal_security_epoch,p.account_state "
                "FROM sbam.customer_session_admissions a JOIN sbam.global_principals p "
                "ON p.principal_id=a.principal_id WHERE a.id=:id"
            ),
            admission,
        ).one()
        assert tuple(row) == (1, 2, "DISABLED")
    # FK-valid retained history is deliberately not an authorization decision.
