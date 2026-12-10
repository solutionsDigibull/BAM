"""Local relational shape tests with SQLite, not PG/RLS/trigger/durability acceptance."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4, uuid5

import pytest
from sbam_api.identity.session_models import (
    CustomerAdmission,
    CustomerSecurityEpoch,
    CustomerSessionChallenge,
    CustomerSessionLease,
    CustomerSessionOperation,
)
from sqlalchemy import (
    Column,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    Uuid,
    create_engine,
    event,
    insert,
    update,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

MODELS = (
    CustomerAdmission,
    CustomerSecurityEpoch,
    CustomerSessionChallenge,
    CustomerSessionLease,
    CustomerSessionOperation,
)
NOW = datetime(2026, 12, 4, tzinfo=UTC)


@pytest.fixture
def database() -> Iterator[tuple[Session, dict[str, Table], dict[str, Any]]]:
    metadata = MetaData(schema="sbam")
    for name in ("users", "projects"):
        Table(
            name,
            metadata,
            Column("id", Uuid, primary_key=True),
            Column("tenant_id", Uuid, nullable=False),
            UniqueConstraint("tenant_id", "id"),
        )
    Table(
        "identity_issuers",
        metadata,
        Column("issuer_id", Uuid, primary_key=True),
        Column("issuer_uri", String(2048), nullable=False),
        UniqueConstraint("issuer_id", "issuer_uri"),
    )
    Table(
        "tenant_principal_bindings",
        metadata,
        Column("tenant_id", Uuid, primary_key=True),
        Column("user_id", Uuid, primary_key=True),
        Column("principal_id", Uuid, nullable=False),
        UniqueConstraint("tenant_id", "user_id", "principal_id"),
    )
    Table(
        "global_session_families",
        metadata,
        Column("family_id", Uuid, primary_key=True),
        Column("principal_id", Uuid, nullable=False),
        Column("issuer_id", Uuid, nullable=False),
        Column("subject", String(255), nullable=False),
        Column("keycloak_sid", String(255), nullable=False),
        UniqueConstraint("family_id", "principal_id", "issuer_id", "subject", "keycloak_sid"),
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
    actor, tenant, other = uuid4(), uuid4(), uuid4()
    values = {
        "tenant_id": tenant,
        "id": uuid4(),
        "created_at": NOW,
        "updated_at": NOW,
        "row_version": 1,
    }
    session = Session(engine)
    session.execute(insert(metadata.tables["sbam.users"]), {"id": actor, "tenant_id": tenant})
    session.execute(insert(metadata.tables["sbam.users"]), {"id": other, "tenant_id": uuid4()})
    principal, issuer, family_id = (
        uuid5(actor, "principal"),
        uuid5(tenant, "issuer"),
        uuid5(actor, "family"),
    )
    session.execute(
        insert(metadata.tables["sbam.identity_issuers"]),
        {
            "issuer_id": issuer,
            "issuer_uri": "https://idp.example",
        },
    )
    session.execute(
        insert(metadata.tables["sbam.tenant_principal_bindings"]),
        {
            "tenant_id": tenant,
            "user_id": actor,
            "principal_id": principal,
        },
    )
    session.execute(
        insert(metadata.tables["sbam.global_session_families"]),
        {
            "family_id": family_id,
            "principal_id": principal,
            "issuer_id": issuer,
            "subject": "subject",
            "keycloak_sid": "sid",
        },
    )
    session.commit()
    try:
        yield (
            session,
            {
                model.__tablename__: metadata.tables["sbam." + model.__tablename__]
                for model in MODELS
            },
            {**values, "actor_id": actor, "foreign_actor": other},
        )
    finally:
        session.close()
        engine.dispose()


def admission(values: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in {
            **values,
            "principal_id": uuid5(values["actor_id"], "principal"),
            "issuer_id": uuid5(values["tenant_id"], "issuer"),
            "family_id": uuid5(values["actor_id"], "family"),
            "principal_security_epoch": 1,
            "family_generation": 1,
            "tenant_binding_revision": 1,
            "issuer": "https://idp.example",
            "subject": "subject",
            "keycloak_sid": "sid",
            "auth_generation": 1,
            "latest_full_auth_at": NOW,
            "deny_until": NOW + timedelta(hours=12),
            "revoked": False,
        }.items()
        if key != "foreign_actor"
    }


def test_session_schema_cross_tenant_actor_cannot_parent_admission(
    database: tuple[Session, dict[str, Table], dict[str, Any]],
) -> None:
    session, tables, values = database
    row = admission(values)
    row["actor_id"] = values["foreign_actor"]
    with pytest.raises(IntegrityError):
        session.execute(insert(tables["customer_session_admissions"]), row)


@pytest.mark.parametrize("epoch", [0, 1])
def test_security_epoch_has_independent_positive_counter(
    database: tuple[Session, dict[str, Table], dict[str, Any]], epoch: int
) -> None:
    session, tables, values = database
    row = {key: value for key, value in values.items() if key != "foreign_actor"}
    row["security_epoch"] = epoch
    if epoch == 0:
        with pytest.raises(IntegrityError):
            session.execute(insert(tables["customer_security_epochs"]), row)
    else:
        session.execute(insert(tables["customer_security_epochs"]), row)
        session.commit()


def test_session_schema_same_external_binding_retained_once(
    database: tuple[Session, dict[str, Table], dict[str, Any]],
) -> None:
    session, tables, values = database
    row = admission(values)
    session.execute(insert(tables["customer_session_admissions"]), row)
    session.commit()
    row["id"] = uuid4()
    with pytest.raises(IntegrityError):
        session.execute(insert(tables["customer_session_admissions"]), row)


@pytest.mark.parametrize(
    "field", ["principal_id", "issuer_id", "family_id", "issuer", "subject", "keycloak_sid"]
)
def test_session_admission_cannot_mix_tenant_actor_and_central_family(
    database: tuple[Session, dict[str, Table], dict[str, Any]],
    field: str,
) -> None:
    session, tables, values = database
    row = admission(values)
    row[field] = uuid4() if field.endswith("_id") else "other-qualified-value"
    with pytest.raises(IntegrityError):
        session.execute(insert(tables["customer_session_admissions"]), row)


@pytest.mark.parametrize(
    "field", ["principal_security_epoch", "family_generation", "tenant_binding_revision"]
)
@pytest.mark.parametrize("fault", ["zero", "missing"])
def test_session_admission_central_versions_required_not_invented_defaults(
    database: tuple[Session, dict[str, Table], dict[str, Any]],
    field: str,
    fault: str,
) -> None:
    session, tables, values = database
    row = admission(values)
    if fault == "zero":
        row[field] = 0
    else:
        row.pop(field)
    with pytest.raises(IntegrityError):
        session.execute(insert(tables["customer_session_admissions"]), row)


def test_session_admission_captures_versions_without_fk_to_mutable_live_epochs(
    database: tuple[Session, dict[str, Table], dict[str, Any]],
) -> None:
    session, tables, values = database
    row = admission(values)
    row.update(principal_security_epoch=7, family_generation=3, tenant_binding_revision=4)
    # Live versions must be compared by the guarded adapter. They are intentionally not
    # FK parents: changing live versions must not make a revoke fail on old admissions.
    session.execute(insert(tables["customer_session_admissions"]), row)
    session.commit()


@pytest.mark.parametrize(
    "fault", ["empty_binding", "index_bytes", "terminal_pair", "generation", "retention"]
)
def test_session_admission_invalid_lineage_refused(
    database: tuple[Session, dict[str, Table], dict[str, Any]], fault: str
) -> None:
    session, tables, values = database
    row = admission(values)
    if fault == "empty_binding":
        row["keycloak_sid"] = ""
    elif fault == "index_bytes":
        row["issuer"] = "x" * 2000
    elif fault == "terminal_pair":
        row["revoked"] = True
    elif fault == "generation":
        row["auth_generation"] = 0
    else:
        row["deny_until"] = NOW - timedelta(seconds=1)
    with pytest.raises(IntegrityError):
        session.execute(insert(tables["customer_session_admissions"]), row)


def test_session_schema_tombstone_cannot_be_soft_deleted(
    database: tuple[Session, dict[str, Table], dict[str, Any]],
) -> None:
    session, tables, values = database
    row = admission(values)
    table = tables["customer_session_admissions"]
    session.execute(insert(table), row)
    session.commit()
    with pytest.raises(IntegrityError):
        session.execute(update(table).where(table.c.id == row["id"]).values(deleted_at=NOW))


def lease(values: dict[str, Any], parent: dict[str, Any]) -> dict[str, Any]:
    return {
        **{key: value for key, value in values.items() if key != "foreign_actor"},
        "id": uuid4(),
        "admission_id": parent["id"],
        "project_id": None,
        "context_key": "tenant",
        "client_id": "web",
        "auth_generation": 1,
        "grant_epoch": 1,
        "recovery_generation": 1,
        "deployment_id": "test",
        "initial_auth_at": NOW,
        "last_interactive_at": NOW,
        "observed_at": NOW,
        "step_up_at": None,
        "idle_seconds": 600,
        "absolute_seconds": 3600,
        "token_seconds": 120,
        "step_up_seconds": 120,
        "revoked": False,
    }


@pytest.mark.parametrize(
    "fault", ["actor", "context", "clock", "step_up", "caps", "epoch", "terminal", "duplicate"]
)
def test_session_lease_binding_timing_and_uniqueness(
    database: tuple[Session, dict[str, Table], dict[str, Any]],
    fault: str,
) -> None:
    session, tables, values = database
    parent = admission(values)
    session.execute(insert(tables["customer_session_admissions"]), parent)
    session.commit()
    row = lease(values, parent)
    changes: dict[str, dict[str, Any]] = {
        "actor": {"actor_id": values["foreign_actor"]},
        "context": {"context_key": "project:unbound"},
        "clock": {"last_interactive_at": NOW - timedelta(seconds=1)},
        "step_up": {"step_up_at": NOW + timedelta(seconds=1)},
        "caps": {"idle_seconds": 3601},
        "epoch": {"grant_epoch": 0},
        "terminal": {"terminal_reason": "expired"},
        "duplicate": {},
    }
    if fault == "duplicate":
        session.execute(insert(tables["customer_session_leases"]), row)
        session.commit()
        row["id"] = uuid4()
    row.update(changes[fault])
    with pytest.raises(IntegrityError):
        session.execute(insert(tables["customer_session_leases"]), row)


@pytest.mark.parametrize(
    "fault", ["valid", "late_consume", "empty_client", "retention", "nonce", "generation"]
)
def test_session_challenge_window_and_binding(
    database: tuple[Session, dict[str, Table], dict[str, Any]],
    fault: str,
) -> None:
    session, tables, values = database
    parent = admission(values)
    session.execute(insert(tables["customer_session_admissions"]), parent)
    session.commit()
    row = {
        **{key: value for key, value in values.items() if key != "foreign_actor"},
        "id": uuid4(),
        "admission_id": parent["id"],
        "prior_generation": 1,
        "client_id": "web",
        "context_key": "tenant",
        "nonce_digest": "a" * 64,
        "started_at": NOW,
        "expires_at": NOW + timedelta(minutes=2),
        "deny_until": NOW + timedelta(hours=12),
        "consumed_at": None,
    }
    changes: dict[str, dict[str, Any]] = {
        "valid": {},
        "late_consume": {"consumed_at": row["expires_at"]},
        "empty_client": {"client_id": ""},
        "retention": {"deny_until": NOW},
        "nonce": {"nonce_digest": "short"},
        "generation": {"prior_generation": 0},
    }
    row.update(changes[fault])
    if fault == "valid":
        session.execute(insert(tables["customer_session_challenges"]), row)
        session.commit()
        return
    with pytest.raises(IntegrityError):
        session.execute(insert(tables["customer_session_challenges"]), row)


@pytest.mark.parametrize(
    "fault",
    [
        "valid",
        "partial_caps",
        "unsafe_caps",
        "missing_caps",
        "missing_expiry",
        "retention",
        "replay_outcome",
        "allow_revoked",
        "allow_expired",
        "deny_allowed",
        "deny_unavailable",
    ],
)
def test_session_journal_incomplete_or_noncommitted_allow(
    database: tuple[Session, dict[str, Table], dict[str, Any]],
    fault: str,
) -> None:
    session, tables, values = database
    row = {
        **{key: value for key, value in values.items() if key != "foreign_actor"},
        "operation_id": "request-1",
        "fingerprint": "b" * 64,
        "context_key": "tenant",
        "result_outcome": "allow",
        "result_reason": "allowed",
        "result_revision": 1,
        "result_expires_at": NOW + timedelta(minutes=2),
        "result_idle_seconds": 600,
        "result_absolute_seconds": 3600,
        "result_token_seconds": 120,
        "result_step_up_seconds": 120,
        "deny_until": NOW + timedelta(hours=12),
    }
    changes: dict[str, dict[str, Any]] = {
        "valid": {},
        "partial_caps": {"result_token_seconds": None},
        "unsafe_caps": {"result_token_seconds": 301},
        "missing_caps": {
            key: None
            for key in (
                "result_idle_seconds",
                "result_absolute_seconds",
                "result_token_seconds",
                "result_step_up_seconds",
            )
        },
        "missing_expiry": {"result_expires_at": None},
        "retention": {"deny_until": NOW},
        "replay_outcome": {"result_outcome": "replay"},
        "allow_revoked": {"result_reason": "revoked"},
        "allow_expired": {"result_reason": "idle_expired"},
        "deny_allowed": {"result_outcome": "deny"},
        "deny_unavailable": {
            "result_outcome": "deny",
            "result_reason": "security_state_unavailable",
        },
    }
    row.update(changes[fault])
    if fault == "valid":
        session.execute(insert(tables["customer_session_operations"]), row)
        session.commit()
        return
    with pytest.raises(IntegrityError):
        session.execute(insert(tables["customer_session_operations"]), row)
