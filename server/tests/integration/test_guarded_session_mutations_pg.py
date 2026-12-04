"""Actual PG lease/journal atomicity; synthetic authority, not production auth acceptance.

Reuses the explicitly owned bootstrap fixture. No live/default URL. Minimal parents and
fixture probe privileges are not canonical migrations or approved production permissions.
"""

from collections.abc import Iterator
from datetime import timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from sbam_api.identity.repositories.session import GuardedSessionReader
from sbam_api.identity.repositories.session_mutations import (
    GuardedSessionMutations,
    SessionMutationUnavailableError,
)
from sbam_api.identity.session_models import CustomerSessionLease, CustomerSessionOperation
from sbam_api.identity.session_policy import Binding, SessionRole, defaults
from sbam_api.identity.session_transactions import (
    Coordinator,
    CurrentAuthority,
    CustomerContext,
    Journal,
    Outcome,
    RecoveryPermit,
    Request,
    SessionSnapshot,
)
from sqlalchemy import Column, Engine, Table, UniqueConstraint, Uuid, insert, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import test_central_identity_security_pg as central_fixture
from .test_central_identity_security_pg import (
    NOW,
    _admission,
)
from .test_central_identity_security_pg import (
    _stack_up as _stack_up,
)
from .test_central_identity_security_pg import (
    records as records,
)

_base_database = central_fixture.database

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def database(
    _base_database: tuple[Engine, Engine, dict[str, Table]],
) -> tuple[Engine, Engine, dict[str, Table]]:
    owner, probe, tables = _base_database
    metadata = tables["customer_session_admissions"].metadata
    Table(
        "projects",
        metadata,
        Column("id", Uuid, primary_key=True),
        Column("tenant_id", Uuid, nullable=False),
        UniqueConstraint("tenant_id", "id"),
    )
    metadata.tables["sbam.projects"].create(owner)
    for model in (CustomerSessionLease, CustomerSessionOperation):
        table = cast(Table, model.__table__).to_metadata(metadata)
        table.create(owner)
        tables[table.name] = table
    with probe.connect() as connection:
        role = connection.scalar(text("SELECT session_user"))
    assert isinstance(role, str) and role.startswith("central_probe_")
    with owner.begin() as connection:
        connection.execute(
            text(f'GRANT SELECT, UPDATE ON sbam.customer_session_leases TO "{role}"')
        )
        connection.execute(
            text(f'GRANT SELECT, INSERT ON sbam.customer_session_operations TO "{role}"')
        )
    return owner, probe, tables


class FixtureGuard:
    """Synthetic authority fixture ONLY; proves no production current authority."""

    def __init__(self, session: Session, context: CustomerContext) -> None:
        self.session, self.context = session, context
        self.root = session.get_transaction()

    def assert_held(self, session: Session, context: CustomerContext) -> None:
        assert session is self.session and context == self.context
        assert session.get_transaction() is self.root and session.in_transaction()

    def assert_admission(self, session: Session, context: CustomerContext, admission: Any) -> None:
        self.assert_held(session, context)
        assert admission.actor_id == UUID(context.actor_id)
        assert admission.tenant_id == UUID(context.tenant_id)


@pytest.fixture
def enrolled(
    database: tuple[Engine, Engine, dict[str, Table]], records: dict[str, Any]
) -> tuple[CustomerContext, Binding, dict[str, Any]]:
    owner, _, tables = database
    admission = _admission(records)
    lease_id = uuid4()
    with owner.begin() as connection:
        connection.execute(insert(tables["customer_session_admissions"]), admission)
        connection.execute(
            insert(tables["customer_session_leases"]),
            {
                "id": lease_id,
                "tenant_id": records["tenant"],
                "actor_id": records["user"],
                "admission_id": admission["id"],
                "project_id": None,
                "context_key": "tenant",
                "client_id": "web",
                "auth_generation": 1,
                "grant_epoch": 1,
                "recovery_generation": 1,
                "deployment_id": "deployment",
                "initial_auth_at": NOW,
                "last_interactive_at": NOW,
                "observed_at": NOW,
                "idle_seconds": 1800,
                "absolute_seconds": 43200,
                "token_seconds": 300,
                "step_up_seconds": 300,
                "revoked": False,
                "created_at": NOW,
                "updated_at": NOW,
                "row_version": 1,
            },
        )
    context = CustomerContext(str(records["user"]), str(records["tenant"]))
    binding = Binding(
        admission["issuer"], "subject", "sid", str(lease_id), "web", context.tenant_id, 1
    )
    return context, binding, {**records, "lease": lease_id}


@pytest.fixture
def loaded(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
) -> Iterator[tuple[Session, GuardedSessionReader, SessionSnapshot, Journal]]:
    _, probe, _ = database
    context, binding, _ = enrolled
    session = Session(probe, expire_on_commit=False)
    session.info["tenant_id"] = UUID(context.tenant_id)
    session.connection()
    reader = GuardedSessionReader(session, context, FixtureGuard(session, context))
    original = reader.load(binding)
    assert original is not None
    _, result = _decision(original)
    try:
        yield session, reader, original, Journal(context, "a" * 64, result)
    finally:
        reader.close()
        session.rollback()
        session.close()


def _decision(original: SessionSnapshot) -> tuple[SessionSnapshot, Any]:
    changed, result = Coordinator._decide(
        Request("request", original.context, original.lease.binding),
        original,
        CurrentAuthority(original.context, original.lease.binding, (defaults(SessionRole.FDE),)),
        RecoveryPermit(original.context, "deployment", 1, NOW + timedelta(seconds=60)),
        NOW + timedelta(seconds=1),
    )
    assert changed is not None
    return changed, result


def _observed(owner: Engine, values: dict[str, Any]) -> tuple[int, int]:
    with owner.connect() as connection:
        version = connection.scalar(
            text("SELECT row_version FROM sbam.customer_session_leases WHERE id=:lease"), values
        )
        count = connection.scalar(
            text("SELECT count(*) FROM sbam.customer_session_operations WHERE tenant_id=:tenant"),
            values,
        )
        assert isinstance(version, int) and isinstance(count, int)
        return version, count


def _apply(loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal]) -> None:
    session, reader, original, journal = loaded
    changed, _ = _decision(original)
    GuardedSessionMutations(session, original.context, reader).apply(
        original, changed, journal, retain_until=NOW + timedelta(days=1)
    )


def test_guarded_pg_lease_and_journal_commit_together(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
) -> None:
    _apply(loaded)
    loaded[0].commit()
    assert _observed(database[0], enrolled[2]) == (2, 1)


def test_guarded_pg_owner_rollback_removes_both_writes(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
) -> None:
    _apply(loaded)
    loaded[0].rollback()
    assert _observed(database[0], enrolled[2]) == (1, 0)


@pytest.mark.parametrize("failure_call", [2, 3])
def test_guarded_pg_postwrite_guard_failure_rolls_back_all(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
    monkeypatch: pytest.MonkeyPatch,
    failure_call: int,
) -> None:
    original_assert = loaded[1].assert_loaded
    calls = 0

    def interrupted(*args: Any) -> None:
        nonlocal calls
        calls += 1
        original_assert(*args)
        if calls == failure_call:
            raise RuntimeError("synthetic postwait fence refusal")

    monkeypatch.setattr(loaded[1], "assert_loaded", interrupted)
    with pytest.raises(RuntimeError, match="postwait fence refusal"):
        _apply(loaded)
    loaded[0].rollback()
    assert _observed(database[0], enrolled[2]) == (1, 0)


def test_guarded_pg_duplicate_journal_rolls_back_lease_update(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
) -> None:
    owner, _, tables = database
    original, journal = loaded[2], loaded[3]
    result = journal.result
    with owner.begin() as connection:
        connection.execute(
            insert(tables["customer_session_operations"]),
            {
                "tenant_id": UUID(original.context.tenant_id),
                "actor_id": UUID(original.context.actor_id),
                "operation_id": result.operation_id,
                "fingerprint": journal.fingerprint,
                "context_key": "tenant",
                "result_outcome": "allow",
                "result_reason": "allowed",
                "result_revision": 2,
                "result_expires_at": result.expires_at,
                "result_idle_seconds": 1800,
                "result_absolute_seconds": 43200,
                "result_token_seconds": 300,
                "result_step_up_seconds": 300,
                "deny_until": NOW + timedelta(days=1),
                "created_at": NOW,
                "updated_at": NOW,
                "row_version": 1,
            },
        )
    with pytest.raises(IntegrityError):
        _apply(loaded)
    loaded[0].rollback()
    assert _observed(owner, enrolled[2]) == (1, 1)


def test_guarded_pg_stale_revision_refuses_before_journal(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
) -> None:
    loaded[0].execute(
        text("UPDATE sbam.customer_session_leases SET row_version=2 WHERE id=:lease"), enrolled[2]
    )
    with pytest.raises(SessionMutationUnavailableError, match="revision unavailable"):
        _apply(loaded)
    loaded[0].rollback()
    assert _observed(database[0], enrolled[2]) == (1, 0)


def test_guarded_pg_old_root_handle_cannot_write_after_commit(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
) -> None:
    loaded[0].commit()
    with pytest.raises(ValueError, match="transaction unavailable"):
        _apply(loaded)
    assert _observed(database[0], enrolled[2]) == (1, 0)


def test_guarded_pg_committed_journal_decodes_only_as_nonauthorizing_replay(
    database: tuple[Engine, Engine, dict[str, Table]],
    enrolled: tuple[CustomerContext, Binding, dict[str, Any]],
    loaded: tuple[Session, GuardedSessionReader, SessionSnapshot, Journal],
) -> None:
    _apply(loaded)
    loaded[0].commit()
    with Session(database[1]) as session:
        session.info["tenant_id"] = UUID(enrolled[0].tenant_id)
        session.connection()
        reader = GuardedSessionReader(session, enrolled[0], FixtureGuard(session, enrolled[0]))
        journal = reader.lookup("request")
        assert journal is not None and journal.result.outcome == Outcome.REPLAY
        assert journal.result.authorizes is False
