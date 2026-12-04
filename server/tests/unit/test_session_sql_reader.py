"""Synthetic Session/compiled-query wiring proof, not actual PostgreSQL locks/RLS."""

from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sbam_api.identity.repositories.session import AuthorityReadGuard, GuardedSessionReader
from sbam_api.identity.session_models import (
    CustomerAdmission,
    CustomerSessionLease,
    CustomerSessionOperation,
)
from sbam_api.identity.session_sql import decode_snapshot
from sbam_api.identity.session_transactions import CustomerContext, Outcome
from sqlalchemy.dialects.postgresql.base import PGDialect
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Session

NOW = datetime(2026, 12, 4, tzinfo=UTC)
# SQLAlchemy exposes an untyped dialect constructor; this factory is test infrastructure.
postgres_dialect = cast(Callable[[], Dialect], PGDialect)


class World:
    def __init__(self) -> None:
        tenant, actor, admission_id = uuid4(), uuid4(), uuid4()
        self.context = CustomerContext(str(actor), str(tenant))
        self.admission = CustomerAdmission(
            principal_id=uuid4(),
            issuer_id=uuid4(),
            family_id=uuid4(),
            principal_security_epoch=1,
            family_generation=1,
            tenant_binding_revision=1,
            id=admission_id,
            tenant_id=tenant,
            actor_id=actor,
            issuer="https://idp.example",
            subject="subject",
            keycloak_sid="sid",
            auth_generation=1,
            latest_full_auth_at=NOW,
            revoked=False,
            terminal_reason=None,
            deny_until=NOW + timedelta(hours=12),
            deleted_at=None,
        )
        self.lease = CustomerSessionLease(
            id=uuid4(),
            tenant_id=tenant,
            actor_id=actor,
            admission_id=admission_id,
            project_id=None,
            context_key="tenant",
            client_id="web",
            auth_generation=1,
            grant_epoch=1,
            recovery_generation=1,
            deployment_id="cell",
            initial_auth_at=NOW,
            created_at=NOW,
            last_interactive_at=NOW,
            observed_at=NOW,
            step_up_at=None,
            idle_seconds=600,
            absolute_seconds=3600,
            token_seconds=120,
            step_up_seconds=120,
            revoked=False,
            terminal_reason=None,
            row_version=1,
            deleted_at=None,
        )
        self.binding = decode_snapshot(self.admission, self.lease, self.context).lease.binding
        self.mock = Mock(spec=Session)
        self.mock.get_transaction.return_value = object()
        self.mock.in_transaction.return_value = True
        self.mock.in_nested_transaction.return_value = False
        self.mock.is_active = True
        self.mock.info = {"tenant_id": tenant}
        self.mock.new, self.mock.dirty, self.mock.deleted = (), (), ()
        self.mock.get_bind.return_value = SimpleNamespace(
            dialect=SimpleNamespace(name="postgresql")
        )
        self.mock.no_autoflush = nullcontext()
        self.session = cast(Session, self.mock)
        self.guard = Mock(spec=AuthorityReadGuard)

    def reader(self) -> GuardedSessionReader:
        return GuardedSessionReader(self.session, self.context, self.guard)

    def history(self) -> CustomerSessionOperation:
        return CustomerSessionOperation(
            id=uuid4(),
            tenant_id=UUID(self.context.tenant_id),
            actor_id=UUID(self.context.actor_id),
            operation_id="request",
            fingerprint="a" * 64,
            context_key="tenant",
            result_outcome="allow",
            result_reason="allowed",
            result_revision=1,
            result_expires_at=NOW + timedelta(minutes=2),
            result_idle_seconds=600,
            result_absolute_seconds=3600,
            result_token_seconds=120,
            result_step_up_seconds=120,
            deny_until=NOW + timedelta(hours=12),
            created_at=NOW,
            deleted_at=None,
        )


def test_session_reader_exact_scoped_peek_then_admission_then_lease_lock() -> None:
    world = World()
    world.mock.scalar.side_effect = [world.admission.id, world.admission, world.lease]
    state = world.reader().load(world.binding)
    assert state is not None and state.context == world.context
    statements = [call.args[0] for call in world.mock.scalar.call_args_list]
    compiled = [stmt.compile(dialect=postgres_dialect()) for stmt in statements]
    assert len(compiled) == 3 and "FOR UPDATE" not in str(compiled[0])
    assert "customer_session_admissions" in str(compiled[1]) and "FOR UPDATE" in str(compiled[1])
    assert "customer_session_leases" in str(compiled[2]) and "FOR UPDATE" in str(compiled[2])
    for statement, sql in zip(statements, compiled, strict=True):
        assert UUID(world.context.tenant_id) in sql.params.values()
        assert UUID(world.context.actor_id) in sql.params.values()
        assert statement.get_execution_options()["populate_existing"] is True
    assert world.guard.assert_held.call_count == 8  # includes post-admission guard callback check
    world.guard.assert_admission.assert_called_once_with(
        world.session, world.context, world.admission
    )
    world.mock.flush.assert_not_called()
    world.mock.commit.assert_not_called()
    world.mock.rollback.assert_not_called()


@pytest.mark.parametrize(
    "fault",
    [
        "no_transaction",
        "ended",
        "failed",
        "sqlite",
        "tenant",
        "bypass",
        "new",
        "dirty",
        "deleted",
        "nested",
        "split_bind",
    ],
)
def test_session_reader_refuses_invalid_transaction_or_unbound_context_before_sql(
    fault: str,
) -> None:
    world = World()
    if fault == "no_transaction":
        world.mock.get_transaction.return_value = None
    elif fault == "ended":
        world.mock.in_transaction.return_value = False
    elif fault == "failed":
        world.mock.is_active = False
    elif fault == "sqlite":
        world.mock.get_bind.return_value.dialect.name = "sqlite"
    elif fault == "tenant":
        world.mock.info["tenant_id"] = uuid4()
    elif fault in {"new", "dirty", "deleted"}:
        setattr(world.mock, fault, (object(),))
    elif fault == "nested":
        world.mock.in_nested_transaction.return_value = True
    elif fault == "split_bind":
        original_bind = world.mock.get_bind.return_value
        world.mock.get_bind.side_effect = lambda **kw: object() if kw else original_bind
    else:
        world.mock.info["rls_bypass"] = True
    with pytest.raises(ValueError, match="authority transaction unavailable"):
        world.reader()
    world.mock.scalar.assert_not_called()


@pytest.mark.parametrize(
    "fault",
    [
        "replaced",
        "closed",
        "guard_refuses",
        "rebound",
        "ended_during_guard",
        "rebound_during_guard",
        "dirty_during_guard",
        "changed_bind",
    ],
)
def test_session_reader_lifetime_or_guard_failure_prevents_read(fault: str) -> None:
    world = World()
    reader = world.reader()
    if fault == "replaced":
        world.mock.get_transaction.return_value = object()
    elif fault == "closed":
        reader.close()
    elif fault == "guard_refuses":
        world.guard.assert_held.side_effect = ValueError("synthetic guard refusal")
    elif fault == "rebound":
        world.mock.info["tenant_id"] = uuid4()
    elif fault == "changed_bind":
        world.mock.get_bind.return_value = SimpleNamespace(
            dialect=SimpleNamespace(name="postgresql")
        )
    else:

        def end(*args: object) -> None:
            if fault == "rebound_during_guard":
                world.mock.info["tenant_id"] = uuid4()
            elif fault == "dirty_during_guard":
                world.mock.dirty = (object(),)
            else:
                world.mock.get_transaction.return_value = object()

        world.guard.assert_held.side_effect = end
    with pytest.raises(ValueError):
        reader.load(world.binding)
    world.mock.scalar.assert_not_called()
    world.mock.close.assert_not_called()


@pytest.mark.parametrize("fault", ["transaction", "guard", "context"])
def test_session_reader_rechecks_after_blocking_query_before_exposing_result(fault: str) -> None:
    world = World()
    reader = world.reader()

    def after_query(statement: Any) -> UUID:
        if fault == "transaction":
            world.mock.get_transaction.return_value = object()
        elif fault == "guard":
            world.guard.assert_held.side_effect = ValueError("synthetic guard refusal")
        else:
            world.mock.info["tenant_id"] = uuid4()
        return world.admission.id

    world.mock.scalar.side_effect = after_query
    with pytest.raises(ValueError):
        reader.load(world.binding)
    assert world.mock.scalar.call_count == 1


@pytest.mark.parametrize("missing", [0, 1, 2])
def test_session_reader_missing_record_never_enrolls_or_commits(missing: int) -> None:
    world = World()
    results = [world.admission.id, world.admission, world.lease]
    results[missing] = None
    world.mock.scalar.side_effect = results
    assert world.reader().load(world.binding) is None
    assert world.mock.scalar.call_count == missing + 1
    world.mock.add.assert_not_called()
    world.mock.commit.assert_not_called()


def test_session_reader_locator_change_during_wait_is_revalidated() -> None:
    world = World()
    world.lease.admission_id = uuid4()
    world.mock.scalar.side_effect = [world.admission.id, world.admission, world.lease]
    with pytest.raises(ValueError, match="stored session binding"):
        world.reader().load(world.binding)


def test_session_reader_foreign_requested_tenant_has_no_query() -> None:
    world = World()
    binding = replace(world.binding, tenant_id=str(uuid4()))
    assert world.reader().load(binding) is None
    world.mock.scalar.assert_not_called()


def test_session_reader_different_grant_binding_does_not_expose_snapshot() -> None:
    world = World()
    world.mock.scalar.side_effect = [world.admission.id, world.admission, world.lease]
    assert world.reader().load(replace(world.binding, grant_version=2)) is None


def test_session_reader_journal_is_scoped_and_historical_only() -> None:
    world = World()
    world.mock.scalar.return_value = world.history()
    result = world.reader().lookup("request")
    assert result is not None and result.result.outcome == Outcome.REPLAY
    assert not result.result.authorizes
    sql = world.mock.scalar.call_args.args[0].compile(dialect=postgres_dialect())
    assert UUID(world.context.tenant_id) in sql.params.values()
    assert UUID(world.context.actor_id) in sql.params.values()
    assert "request" in sql.params.values()


def test_session_reader_cross_context_journal_is_refused() -> None:
    world = World()
    row = world.history()
    row.context_key = "project:" + str(uuid4())
    world.mock.scalar.return_value = row
    with pytest.raises(ValueError, match="stored session journal"):
        world.reader().lookup("request")


def test_reader_checks_captured_authority_before_reading_lease() -> None:
    w = World()
    w.mock.scalar.side_effect = [w.admission.id, w.admission]
    w.guard.assert_admission.side_effect = ValueError("stale captured authority")
    with pytest.raises(ValueError, match="stale captured authority"):
        w.reader().load(w.binding)
    assert w.mock.scalar.call_count == 2
    w.guard.assert_admission.assert_called_once_with(w.session, w.context, w.admission)


def test_loaded_snapshot_proof_cannot_be_forged_before_read() -> None:
    w = World()
    reader = w.reader()
    state = decode_snapshot(w.admission, w.lease, w.context)
    with pytest.raises(ValueError, match="locked snapshot unavailable"):
        reader.assert_loaded(w.session, w.context, state)


def test_loaded_snapshot_proof_pins_original_state_and_handle() -> None:
    w = World()
    reader = w.reader()
    w.mock.scalar.side_effect = [w.admission.id, w.admission, w.lease]
    state = reader.load(w.binding)
    assert state is not None
    reader.assert_loaded(w.session, w.context, state)
    with pytest.raises(ValueError, match="locked snapshot unavailable"):
        reader.assert_loaded(w.session, w.context, replace(state, revision=state.revision + 1))
    with pytest.raises(ValueError, match="locked snapshot unavailable"):
        reader.assert_loaded(cast(Session, Mock()), w.context, state)
    reader.close()
    with pytest.raises(ValueError):
        reader.assert_loaded(w.session, w.context, state)


def test_failed_reload_invalidates_previous_loaded_snapshot_proof() -> None:
    w = World()
    reader = w.reader()
    w.mock.scalar.side_effect = [w.admission.id, w.admission, w.lease]
    state = reader.load(w.binding)
    assert state is not None
    assert reader.load(replace(w.binding, tenant_id=str(uuid4()))) is None
    with pytest.raises(ValueError, match="locked snapshot unavailable"):
        reader.assert_loaded(w.session, w.context, state)
