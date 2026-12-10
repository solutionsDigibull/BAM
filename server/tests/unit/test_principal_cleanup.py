"""Owned SQLite connections prove cleanup failures cannot advertise reclaimed capacity."""

from collections.abc import Callable
from unittest.mock import Mock

import pytest
from sbam_api.db.session import make_engine
from sbam_api.tenancy.connection_budget import PrincipalConnectionBudget
from sbam_api.tenancy.principal_sessions import (
    PrincipalCleanupError,
    PrincipalSessions,
    PrincipalUnavailableError,
)
from sqlalchemy import Engine
from sqlalchemy.pool import NullPool
from test_tenant_principal_sessions import BINDING, CAP, NOW


@pytest.fixture
def budgets(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[PrincipalConnectionBudget, PrincipalConnectionBudget]:
    process = PrincipalConnectionBudget(limit=1, per_tenant_limit=1)
    shared = PrincipalConnectionBudget(limit=1, per_tenant_limit=1)
    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.PROCESS_CONNECTION_CEILING", process)
    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.verify_principal", lambda *_: None)
    return process, shared


def provider(
    shared: PrincipalConnectionBudget, factory: Callable[..., Engine]
) -> PrincipalSessions:
    return PrincipalSessions(
        issue=lambda _: CAP,
        max_connections=1,
        shared_budget=shared,
        factory=factory,
        clock=lambda: NOW,
    )


def fail() -> None:
    raise RuntimeError("private-cleanup-details")


@pytest.mark.parametrize("fault", ["rollback", "close", "both"])
def test_cleanup_t01_failed_session_cleanup_closes_actual_owned_connection(
    monkeypatch: pytest.MonkeyPatch,
    budgets: tuple[PrincipalConnectionBudget, PrincipalConnectionBudget],
    fault: str,
) -> None:
    process, shared = budgets
    engine = make_engine("sqlite://", poolclass=NullPool)
    svc = provider(shared, lambda _: engine)
    with pytest.raises(PrincipalCleanupError) as caught:
        with svc.open(BINDING) as session:
            connection = session.connection()
            physical = connection.connection.driver_connection
            assert physical is not None
            assert connection.in_transaction()
            if fault in ("rollback", "both"):
                monkeypatch.setattr(session, "rollback", fail)
            if fault in ("close", "both"):
                monkeypatch.setattr(session, "close", fail)
    assert caught.value.connection_closed and not caught.value.capacity_retained
    assert "private" not in str(caught.value) and caught.value.__context__ is None
    assert connection.closed and not connection.in_transaction()
    # A closed SQLAlchemy wrapper alone is insufficient: the actual DBAPI handle is dead.
    import sqlite3

    assert physical is not None
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        physical.execute("SELECT 1")
    assert process.snapshot().active == shared.snapshot().active == 0
    with svc.open(BINDING):
        pass


def test_cleanup_t02_uncertain_physical_cleanup_retains_all_capacity(
    monkeypatch: pytest.MonkeyPatch,
    budgets: tuple[PrincipalConnectionBudget, PrincipalConnectionBudget],
) -> None:
    process, shared = budgets
    engine = make_engine("sqlite://", poolclass=NullPool)
    calls = Mock(side_effect=lambda _: engine)
    svc = provider(shared, calls)
    connection = None
    try:
        with pytest.raises(PrincipalCleanupError) as caught:
            with svc.open(BINDING) as session:
                connection = session.connection()
                close, invalidate = connection.close, connection.invalidate
                monkeypatch.setattr(session, "rollback", fail)
                monkeypatch.setattr(session, "close", fail)
                monkeypatch.setattr(connection, "invalidate", fail)
                monkeypatch.setattr(connection, "close", fail)
        assert caught.value.capacity_retained and not caught.value.connection_closed
        assert connection is not None and not connection.closed and connection.in_transaction()
        assert process.snapshot().active == shared.snapshot().active == 1
        assert not svc._slots.acquire(blocking=False)
        with pytest.raises(PrincipalUnavailableError, match="budget"):
            with svc.open(BINDING):
                pytest.fail("uncertain connection cannot advertise free capacity")
        assert calls.call_count == 1
    finally:
        if connection is not None:
            monkeypatch.setattr(connection, "invalidate", invalidate)
            monkeypatch.setattr(connection, "close", close)
            invalidate()
            close()
        engine.dispose()
    # Test cleanup is not an API for a later request to unpoison the trusted budget.
    assert process.snapshot().active == shared.snapshot().active == 1


def test_cleanup_t03_preserves_initiating_exception_and_redacted_note(
    monkeypatch: pytest.MonkeyPatch,
    budgets: tuple[PrincipalConnectionBudget, PrincipalConnectionBudget],
) -> None:
    process, shared = budgets
    original = ValueError("business refusal")
    svc = provider(shared, lambda _: make_engine("sqlite://", poolclass=NullPool))
    with pytest.raises(ValueError) as caught:
        with svc.open(BINDING) as session:
            monkeypatch.setattr(session, "rollback", fail)
            monkeypatch.setattr(session, "close", fail)
            raise original
    assert caught.value is original
    assert original.__notes__ == ["database principal cleanup failed; owned connection closed"]
    assert process.snapshot().active == shared.snapshot().active == 0


def test_cleanup_t04_dispose_failure_does_not_retain_verified_closed_checkout(
    monkeypatch: pytest.MonkeyPatch,
    budgets: tuple[PrincipalConnectionBudget, PrincipalConnectionBudget],
) -> None:
    process, shared = budgets
    engine = make_engine("sqlite://", poolclass=NullPool)
    dispose = engine.dispose
    svc = provider(shared, lambda _: engine)
    try:
        with pytest.raises(PrincipalCleanupError) as caught:
            with svc.open(BINDING) as session:
                connection = session.connection()
                monkeypatch.setattr(engine, "dispose", fail)
        assert caught.value.connection_closed and connection.closed
        assert process.snapshot().active == shared.snapshot().active == 0
    finally:
        dispose()


def test_cleanup_t05_false_close_success_retains_capacity(
    monkeypatch: pytest.MonkeyPatch,
    budgets: tuple[PrincipalConnectionBudget, PrincipalConnectionBudget],
) -> None:
    process, shared = budgets
    svc = provider(shared, lambda _: make_engine("sqlite://", poolclass=NullPool))
    with pytest.raises(PrincipalCleanupError) as caught:
        with svc.open(BINDING) as session:
            connection = session.connection()
            close = connection.close
            monkeypatch.setattr(
                connection, "close", Mock(side_effect=[RuntimeError("private"), None])
            )
            # Session close does not own the externally bound connection. First explicit
            # close fails; fallback invalidation closes its DBAPI handle even if close lies.
    assert caught.value.capacity_retained
    assert process.snapshot().active == shared.snapshot().active == 1
    close()


def test_cleanup_t06_retained_lease_never_suppresses_initiating_exception() -> None:
    budget = PrincipalConnectionBudget(limit=1, per_tenant_limit=1)
    original = ValueError("initiating refusal")
    with pytest.raises(ValueError) as caught:
        with budget.admit(BINDING.tenant_id) as lease:
            lease.retain()
            raise original
    assert caught.value is original and budget.snapshot().active == 1


def test_cleanup_t07_close_failure_then_real_retry_reclaims_verified_capacity(
    monkeypatch: pytest.MonkeyPatch,
    budgets: tuple[PrincipalConnectionBudget, PrincipalConnectionBudget],
) -> None:
    process, shared = budgets
    svc = provider(shared, lambda _: make_engine("sqlite://", poolclass=NullPool))
    with pytest.raises(PrincipalCleanupError) as caught:
        with svc.open(BINDING) as session:
            connection = session.connection()
            close = connection.close
            attempts = 0

            def retry_close() -> None:
                nonlocal attempts
                attempts += 1
                if attempts == 1:
                    fail()
                close()

            monkeypatch.setattr(connection, "close", retry_close)
    assert attempts == 2 and connection.closed and caught.value.connection_closed
    assert process.snapshot().active == shared.snapshot().active == 0


def test_cleanup_t08_cancellation_is_preserved_after_failed_session_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    budgets: tuple[PrincipalConnectionBudget, PrincipalConnectionBudget],
) -> None:
    import asyncio

    process, shared = budgets
    original = asyncio.CancelledError()
    svc = provider(shared, lambda _: make_engine("sqlite://", poolclass=NullPool))
    with pytest.raises(asyncio.CancelledError) as caught:
        with svc.open(BINDING) as session:
            monkeypatch.setattr(session, "rollback", fail)
            monkeypatch.setattr(session, "close", fail)
            raise original
    assert caught.value is original
    assert process.snapshot().active == shared.snapshot().active == 0
