"""Storage constraints and immutable bindings (#1375; MODEL-T02/T05)."""

from collections.abc import Iterator
from typing import cast
from uuid import UUID, uuid4

import pytest
from identity_persistence import TENANT, approval, operation
from sbam_api.db.base import Base
from sbam_api.identity.approval_models import AccountApproval
from sbam_api.identity.provisioning_models import ProvisioningOperation
from sqlalchemy import Table, create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://", execution_options={"schema_translate_map": {"sbam": None}})
    Base.metadata.create_all(
        engine,
        tables=[
            cast(Table, AccountApproval.__table__),
            cast(Table, ProvisioningOperation.__table__),
        ],
    )
    with Session(engine, expire_on_commit=False) as s:
        yield s
    engine.dispose()


@pytest.mark.parametrize(
    "values",
    [
        dict(attempts=-1),
        dict(attempts=4),
        dict(state="OTHER"),
        dict(state="LOCKED", attempts=2),
        dict(attempts=3),
        dict(key_version=0),
    ],
)
def test_model_t02_approval_constraints(session: Session, values: dict[str, object]) -> None:
    session.add(approval(**values))
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.parametrize(
    "values",
    [
        dict(attempts=11),
        dict(lease_fence=-1),
        dict(lease_owner=uuid4()),
        dict(state="ACTIVE"),
        dict(idp_subject="unexpected"),
        dict(state="COMPLETE", idp_subject=""),
    ],
)
def test_model_t02_operation_constraints(session: Session, values: dict[str, object]) -> None:
    session.add(operation(**values))
    with pytest.raises(IntegrityError):
        session.flush()


def test_model_t02_source_uniqueness(session: Session) -> None:
    source = uuid4()
    session.add_all([operation(source_id=source), operation(source_id=source)])
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.parametrize("tenant", [TENANT, None])
def test_model_t02_idempotency_is_scope_actor_and_session_bound(
    session: Session, tenant: UUID | None
) -> None:
    session.add_all(
        [approval(tenant, idempotency_key="same"), approval(tenant, idempotency_key="same")]
    )
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.parametrize(
    "field,value",
    [
        ("actor_sub", "other"),
        ("request_snapshot", {}),
        ("tenant_id", uuid4()),
        ("code_digest", "c" * 64),
    ],
)
def test_model_t05_binding_is_immutable(session: Session, field: str, value: object) -> None:
    row = approval()
    session.add(row)
    session.flush()
    session.commit()
    setattr(row, field, value)
    with pytest.raises(ValueError, match="immutable"):
        session.flush()


def test_model_t05_delivery_payload_is_not_a_snapshot(session: Session) -> None:
    row = approval()
    row.request_snapshot["code"] = "synthetic"
    session.add(row)
    with pytest.raises(ValueError):
        session.flush()


def test_model_t05_no_credential_or_delivery_columns() -> None:
    for table in (
        cast(Table, AccountApproval.__table__),
        cast(Table, ProvisioningOperation.__table__),
    ):
        assert not {"password", "code", "token", "rendered_body", "mail_context"} & set(
            table.c.keys()
        )


def test_model_t05_subject_cannot_be_replaced(session: Session) -> None:
    row = operation(state="PREPARED", idp_subject="owned")
    session.add(row)
    session.flush()
    session.commit()
    row.idp_subject = "unrelated"
    with pytest.raises(ValueError, match="immutable"):
        session.flush()


@pytest.mark.parametrize("loading", ["expired", "deferred"])
def test_model_t05_subject_guard_loads_previous_value(session: Session, loading: str) -> None:
    from sqlalchemy.orm import load_only

    with Session(session.get_bind()) as writer:
        row = operation(state="PREPARED", idp_subject="original")
        writer.add(row)
        writer.flush()
        identifier = row.id
        writer.commit()
        if loading == "deferred":
            writer.expunge_all()
            loaded = writer.get(
                ProvisioningOperation, identifier, options=[load_only(ProvisioningOperation.id)]
            )
            assert loaded is not None
            row = loaded
        assert "idp_subject" not in row.__dict__
        row.idp_subject = "replacement"
        with pytest.raises(ValueError, match="immutable"):
            writer.flush()
