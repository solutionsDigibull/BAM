"""Relational central-authority shape proof; SQLite is not PG role/trigger acceptance."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import pytest
from sbam_api.identity.central_models import (
    GlobalPrincipal,
    GlobalSecurityOperation,
    GlobalSessionFamily,
    IdentityIssuer,
    PrincipalIdentity,
    TenantPrincipalBinding,
)
from sqlalchemy import (
    Column,
    MetaData,
    Table,
    UniqueConstraint,
    Uuid,
    create_engine,
    delete,
    event,
    insert,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

MODELS = (
    IdentityIssuer,
    GlobalPrincipal,
    PrincipalIdentity,
    TenantPrincipalBinding,
    GlobalSessionFamily,
    GlobalSecurityOperation,
)
NOW = datetime(2026, 12, 4, tzinfo=UTC)


@pytest.fixture
def world() -> Iterator[tuple[Session, dict[str, Table], dict[str, Any]]]:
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
        copied = cast(Table, model.__table__).to_metadata(metadata)
        # Tenant lineage (0090) is proven against PostgreSQL; this fixture has no tenants table.
        for fk in [f for f in copied.foreign_keys if f.target_fullname.endswith("tenants.id")]:
            copied.constraints.discard(fk.constraint)
            fk.parent.foreign_keys.discard(fk)
            copied.foreign_keys.discard(fk)
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {"sbam": None}})

    @event.listens_for(engine, "connect")
    def connect(connection: Any, record: object) -> None:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.create_function("octet_length", 1, lambda value: len(value.encode()))

    metadata.create_all(engine)
    tables = {name.removeprefix("sbam."): table for name, table in metadata.tables.items()}
    values = {
        key: uuid4()
        for key in (
            "audit",
            "tenant",
            "other_tenant",
            "user",
            "other_user",
            "issuer",
            "other_issuer",
            "principal",
            "other_principal",
            "family",
        )
    }
    common = {"created_at": NOW, "updated_at": NOW, "row_version": 1}
    session = Session(engine)
    session.execute(insert(tables["audit_log"]), {"id": values["audit"]})
    for tenant, user in (("tenant", "user"), ("other_tenant", "other_user")):
        session.execute(insert(tables["tenants"]), {"id": values[tenant]})
        session.execute(insert(tables["users"]), {"id": values[user], "tenant_id": values[tenant]})
    for issuer, principal, subject in (
        ("issuer", "principal", "subject"),
        ("other_issuer", "other_principal", "other-subject"),
    ):
        session.execute(
            insert(tables["identity_issuers"]),
            {
                **common,
                "issuer_id": values[issuer],
                "issuer_uri": "https://idp.example/" + issuer,
                "config_version": 1,
                "client_policy_ref": "policy-v1",
                "lifecycle": "ACTIVE",
                "retired_at": None,
                "audit_id": values["audit"],
            },
        )
        session.execute(
            insert(tables["global_principals"]),
            {
                **common,
                "principal_id": values[principal],
                "account_state": "ACTIVE",
                "principal_security_epoch": 1,
                "audit_id": values["audit"],
            },
        )
        session.execute(
            insert(tables["principal_identities"]),
            {
                **common,
                "issuer_id": values[issuer],
                "subject": subject,
                "principal_id": values[principal],
                "binding_state": "ACTIVE",
                "verified_at": NOW,
                "evidence_ref": "verified-evidence-v1",
                "retired_at": None,
                "audit_id": values["audit"],
            },
        )
    session.commit()
    try:
        yield session, tables, {**values, "common": common}
    finally:
        session.close()
        engine.dispose()


def family(values: dict[str, Any]) -> dict[str, Any]:
    return {
        **values["common"],
        "family_id": values["family"],
        "issuer_id": values["issuer"],
        "subject": "subject",
        "principal_id": values["principal"],
        "keycloak_sid": "sid",
        "family_generation": 1,
        "state": "ACTIVE",
        "first_observed_at": NOW,
        "revoked_at": None,
        "retain_until": NOW + timedelta(hours=12),
        "audit_id": values["audit"],
    }


@pytest.mark.parametrize(
    "fault",
    [
        "valid",
        "foreign_principal",
        "foreign_issuer",
        "revoked_without_stamp",
        "active_with_stamp",
        "retention",
        "generation",
        "missing_audit",
    ],
)
def test_central_session_family_binding_state_and_audit(
    world: tuple[Session, dict[str, Table], dict[str, Any]],
    fault: str,
) -> None:
    session, tables, values = world
    row = family(values)
    changes: dict[str, dict[str, Any]] = {
        "valid": {},
        "foreign_principal": {"principal_id": values["other_principal"]},
        "foreign_issuer": {"issuer_id": values["other_issuer"]},
        "revoked_without_stamp": {"state": "REVOKED"},
        "active_with_stamp": {"revoked_at": NOW},
        "retention": {"retain_until": NOW - timedelta(seconds=1)},
        "generation": {"family_generation": 0},
        "missing_audit": {"audit_id": None},
    }
    row.update(changes[fault])
    if fault == "valid":
        session.execute(insert(tables["global_session_families"]), row)
        session.commit()
    else:
        with pytest.raises(IntegrityError):
            session.execute(insert(tables["global_session_families"]), row)


def test_central_sid_issuer_qualified_unique_without_global_sid_collision(
    world: tuple[Session, dict[str, Table], dict[str, Any]],
) -> None:
    session, tables, values = world
    row = family(values)
    session.execute(insert(tables["global_session_families"]), row)
    other = {
        **row,
        "family_id": uuid4(),
        "issuer_id": values["other_issuer"],
        "subject": "other-subject",
        "principal_id": values["other_principal"],
    }
    session.execute(insert(tables["global_session_families"]), other)
    session.commit()
    row["family_id"] = uuid4()
    with pytest.raises(IntegrityError):
        session.execute(insert(tables["global_session_families"]), row)


@pytest.mark.parametrize(
    "fault",
    [
        "valid",
        "wrong_tenant",
        "missing_evidence",
        "missing_audit",
        "retired_without_time",
        "revision",
    ],
)
def test_central_tenant_user_binding_scope_and_verified_state(
    world: tuple[Session, dict[str, Table], dict[str, Any]],
    fault: str,
) -> None:
    session, tables, values = world
    row = {
        **values["common"],
        "tenant_id": values["tenant"],
        "user_id": values["user"],
        "principal_id": values["principal"],
        "binding_state": "ACTIVE",
        "binding_revision": 1,
        "evidence_ref": "verified-evidence-v1",
        "retired_at": None,
        "audit_id": values["audit"],
    }
    changes: dict[str, dict[str, Any]] = {
        "valid": {},
        "wrong_tenant": {"tenant_id": values["other_tenant"]},
        "missing_evidence": {"evidence_ref": None},
        "missing_audit": {"audit_id": None},
        "retired_without_time": {"binding_state": "RETIRED"},
        "revision": {"binding_revision": 0},
    }
    row.update(changes[fault])
    if fault == "valid":
        session.execute(insert(tables["tenant_principal_bindings"]), row)
        session.commit()
    else:
        with pytest.raises(IntegrityError):
            session.execute(insert(tables["tenant_principal_bindings"]), row)


@pytest.mark.parametrize(
    "fault",
    [
        "valid",
        "wrong_principal",
        "global_with_family",
        "family_without_id",
        "pending_with_result",
        "terminal_without_audit",
        "short_result",
        "short_intent",
    ],
)
def test_central_security_operation_scope_and_terminal_result(
    world: tuple[Session, dict[str, Table], dict[str, Any]],
    fault: str,
) -> None:
    session, tables, values = world
    session.execute(insert(tables["global_session_families"]), family(values))
    session.commit()
    row = {
        **values["common"],
        "operation_id": uuid4(),
        "principal_id": values["principal"],
        "family_id": values["family"],
        "operation_kind": "REVOKE_FAMILY",
        "request_key": "request",
        "intent_fingerprint": "a" * 64,
        "state": "COMMITTED",
        "result_fingerprint": "b" * 64,
        "retain_until": NOW + timedelta(hours=12),
        "audit_id": values["audit"],
    }
    changes: dict[str, dict[str, Any]] = {
        "valid": {},
        "wrong_principal": {"principal_id": values["other_principal"]},
        "global_with_family": {"operation_kind": "REVOKE_ALL"},
        "family_without_id": {"family_id": None},
        "pending_with_result": {"state": "PENDING"},
        "terminal_without_audit": {"audit_id": None},
        "short_result": {"result_fingerprint": "short"},
        "short_intent": {"intent_fingerprint": "short"},
    }
    row.update(changes[fault])
    if fault == "valid":
        session.execute(insert(tables["global_security_operations"]), row)
        session.commit()
    else:
        with pytest.raises(IntegrityError):
            session.execute(insert(tables["global_security_operations"]), row)


def test_central_replay_key_cannot_create_second_global_operation(
    world: tuple[Session, dict[str, Table], dict[str, Any]],
) -> None:
    session, tables, values = world
    row = {
        **values["common"],
        "operation_id": uuid4(),
        "principal_id": values["principal"],
        "family_id": None,
        "operation_kind": "REVOKE_ALL",
        "request_key": "request",
        "intent_fingerprint": "a" * 64,
        "state": "PENDING",
        "result_fingerprint": None,
        "retain_until": NOW + timedelta(hours=12),
        "audit_id": None,
    }
    session.execute(insert(tables["global_security_operations"]), row)
    session.commit()
    row["operation_id"], row["intent_fingerprint"] = uuid4(), "c" * 64
    with pytest.raises(IntegrityError):
        session.execute(insert(tables["global_security_operations"]), row)


def test_central_referenced_identity_cannot_cascade_delete_security_history(
    world: tuple[Session, dict[str, Table], dict[str, Any]],
) -> None:
    session, tables, values = world
    session.execute(insert(tables["global_session_families"]), family(values))
    session.commit()
    with pytest.raises(IntegrityError):
        session.execute(
            delete(tables["principal_identities"]).where(
                tables["principal_identities"].c.issuer_id == values["issuer"]
            )
        )


def test_central_audit_reference_missing_refuses_commit_not_just_shape(
    world: tuple[Session, dict[str, Table], dict[str, Any]],
) -> None:
    session, tables, values = world
    row = family(values)
    row["audit_id"] = uuid4()
    session.execute(insert(tables["global_session_families"]), row)
    with pytest.raises(IntegrityError):
        session.commit()


@pytest.mark.parametrize(
    "fault", ["valid", "empty", "utf8_bound", "config", "unaudited", "retired_without_time"]
)
def test_central_issuer_exact_identity_and_publication_bounds(
    world: tuple[Session, dict[str, Table], dict[str, Any]],
    fault: str,
) -> None:
    session, tables, values = world
    row = {
        **values["common"],
        "issuer_id": uuid4(),
        "issuer_uri": "https://new.example",
        "config_version": 1,
        "client_policy_ref": "policy-v1",
        "lifecycle": "ACTIVE",
        "retired_at": None,
        "audit_id": values["audit"],
    }
    changes: dict[str, dict[str, Any]] = {
        "valid": {},
        "empty": {"issuer_uri": ""},
        "utf8_bound": {"issuer_uri": "https://idp.example/" + "é" * 1000},
        "config": {"config_version": 0},
        "unaudited": {"audit_id": None},
        "retired_without_time": {"lifecycle": "RETIRED"},
    }
    row.update(changes[fault])
    if fault == "valid":
        session.execute(insert(tables["identity_issuers"]), row)
        session.commit()
    else:
        with pytest.raises(IntegrityError):
            session.execute(insert(tables["identity_issuers"]), row)


@pytest.mark.parametrize("fault", ["valid", "zero_epoch", "bad_state", "no_audit", "bad_revision"])
def test_central_principal_security_epoch_distinct_from_orm_revision(
    world: tuple[Session, dict[str, Table], dict[str, Any]],
    fault: str,
) -> None:
    session, tables, values = world
    row = {
        **values["common"],
        "principal_id": uuid4(),
        "account_state": "DISABLED",
        "principal_security_epoch": 7,
        "row_version": 42,
        "audit_id": values["audit"],
    }
    changes: dict[str, dict[str, Any]] = {
        "valid": {},
        "zero_epoch": {"principal_security_epoch": 0},
        "bad_state": {"account_state": "GUESS_ACTIVE"},
        "no_audit": {"audit_id": None},
        "bad_revision": {"row_version": 0},
    }
    row.update(changes[fault])
    if fault == "valid":
        session.execute(insert(tables["global_principals"]), row)
        session.commit()
    else:
        with pytest.raises(IntegrityError):
            session.execute(insert(tables["global_principals"]), row)
