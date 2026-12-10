"""A DBAPI close failure must not be mistaken for SQLAlchemy wrapper closure."""

import sqlite3

import pytest
from sbam_api.db.session import make_engine
from sbam_api.tenancy.connection_budget import PrincipalConnectionBudget
from sbam_api.tenancy.principal_sessions import PrincipalCleanupError, PrincipalSessions
from sqlalchemy.pool import NullPool
from test_tenant_principal_sessions import BINDING, CAP, NOW


class FaultyConnection(sqlite3.Connection):
    close_mode = "raise"
    physically_closed = False

    @property
    def closed(self) -> bool:
        return self.physically_closed

    def close(self) -> None:
        if self.close_mode == "raise":
            raise RuntimeError("private-driver-close-details")
        if self.close_mode == "noop":
            return
        super().close()
        self.physically_closed = True


@pytest.mark.parametrize("mode", ["raise", "noop"])
def test_physical_close_refusal_retains_capacity_despite_closed_wrapper(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, mode: str
) -> None:
    physical: list[FaultyConnection] = []

    def create() -> FaultyConnection:
        raw = sqlite3.connect(":memory:", factory=FaultyConnection)
        raw.close_mode = mode
        physical.append(raw)
        return raw

    process = PrincipalConnectionBudget(limit=1, per_tenant_limit=1)
    shared = PrincipalConnectionBudget(limit=1, per_tenant_limit=1)
    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.PROCESS_CONNECTION_CEILING", process)
    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.verify_principal", lambda *_: None)
    engine = make_engine("sqlite://", creator=create, poolclass=NullPool)
    provider = PrincipalSessions(
        issue=lambda _: CAP,
        max_connections=1,
        shared_budget=shared,
        factory=lambda _: engine,
        clock=lambda: NOW,
    )
    try:
        with pytest.raises(PrincipalCleanupError) as caught:
            with provider.open(BINDING) as session:
                connection = session.connection()
                assert connection.exec_driver_sql("SELECT 1").scalar_one() == 1
        assert caught.value.capacity_retained and not caught.value.connection_closed
        assert connection.closed and not connection.in_transaction()
        assert physical[0].execute("SELECT 1").fetchone() == (1,)
        assert process.snapshot().active == shared.snapshot().active == 1
        assert not provider._slots.acquire(blocking=False)
        assert "private-driver-close-details" not in caplog.text
    finally:
        for raw in physical:
            sqlite3.Connection.close(raw)  # owned test-only physical cleanup; no budget reset


def test_checked_pool_close_receipt_occurs_after_driver_not_early_event() -> None:
    from contextlib import ExitStack

    from sbam_api.tenancy.physical_close import PhysicalCloseGuard
    from sqlalchemy import event
    from sqlalchemy.pool import QueuePool

    events: list[str] = []
    budget = PrincipalConnectionBudget(limit=1, per_tenant_limit=1)
    stack = ExitStack()
    stack.enter_context(budget.admit(BINDING.tenant_id))

    class Observed(FaultyConnection):
        def close(self) -> None:
            assert budget.snapshot().active == 1
            events.append("driver")
            super().close()

    raw = sqlite3.connect(":memory:", factory=Observed)
    raw.close_mode = "normal"
    engine = make_engine("sqlite://", creator=lambda: raw, poolclass=QueuePool)
    event.listen(engine, "close", lambda *_: events.append("early-event"))

    def receipt(value: object) -> None:
        assert value is raw and raw.closed
        events.append("confirmed")
        stack.close()
        guard.forget(value)

    guard = PhysicalCloseGuard(engine, on_closed=receipt)
    guard.watch(raw)
    with engine.connect():
        pass  # check-in to a warm pool must not free its physical admission
    assert budget.snapshot().active == 1 and events == []
    engine.dispose()
    assert events == ["early-event", "driver", "confirmed"]
    assert budget.snapshot().active == 0 and guard.unclosed_count == 0
    guard.restore()


def test_uncertain_pool_close_retains_admission_through_stack_finalization(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import gc
    from contextlib import ExitStack

    from sbam_api.tenancy.physical_close import PhysicalCloseError, PhysicalCloseGuard
    from sqlalchemy.pool import QueuePool

    budget = PrincipalConnectionBudget(limit=1, per_tenant_limit=1)
    stack = ExitStack()
    lease = stack.enter_context(budget.admit(BINDING.tenant_id))
    raw = sqlite3.connect(":memory:", factory=FaultyConnection)
    engine = make_engine("sqlite://", creator=lambda: raw, poolclass=QueuePool)
    receipts: list[object] = []

    def uncertain(value: object) -> None:
        assert value is raw
        lease.retain()
        stack.close()

    guard = PhysicalCloseGuard(engine, on_closed=receipts.append, on_uncertain=uncertain)
    guard.watch(raw)
    try:
        with engine.connect():
            pass
        engine.dispose()  # SQLAlchemy swallows the redacted close failure.
        gc.collect()
        assert budget.snapshot().active == 1 and receipts == []
        assert raw.execute("SELECT 1").fetchone() == (1,)
        assert guard.had_failure and guard.unclosed_count == 1
        assert "private-driver-close-details" not in caplog.text
        with pytest.raises(PhysicalCloseError, match="unconfirmed"):
            guard.forget(raw)
        with pytest.raises(PhysicalCloseError, match="unconfirmed"):
            guard.restore()
    finally:
        sqlite3.Connection.close(raw)


def test_terminate_delegation_emits_one_confirmed_receipt() -> None:
    from sbam_api.tenancy.physical_close import PhysicalCloseGuard

    raw = sqlite3.connect(":memory:", factory=FaultyConnection)
    raw.close_mode = "normal"
    receipts: list[object] = []
    engine = make_engine("sqlite://", poolclass=NullPool)
    guard = PhysicalCloseGuard(engine, on_closed=receipts.append)
    guard.watch(raw)
    guard.terminate(raw)
    assert receipts == [raw] and guard.confirmed(raw) and raw.closed
    guard.restore()
    engine.dispose()


def test_close_callback_failure_is_redacted_after_known_physical_close() -> None:
    from sbam_api.tenancy.physical_close import PhysicalCloseError, PhysicalCloseGuard

    raw = sqlite3.connect(":memory:", factory=FaultyConnection)
    raw.close_mode = "normal"
    engine = make_engine("sqlite://", poolclass=NullPool)

    def broken(_: object) -> None:
        raise RuntimeError("private-callback-details")

    guard = PhysicalCloseGuard(engine, on_closed=broken)
    guard.watch(raw)
    with pytest.raises(PhysicalCloseError) as caught:
        guard.close(raw)
    assert guard.confirmed(raw) and guard.had_failure
    assert "private" not in str(caught.value)
    guard.restore()
    engine.dispose()


def test_double_close_guard_ownership_refuses() -> None:
    from sbam_api.tenancy.physical_close import PhysicalCloseError, PhysicalCloseGuard

    engine = make_engine("sqlite://", poolclass=NullPool)
    guard = PhysicalCloseGuard(engine)
    with pytest.raises(PhysicalCloseError, match="already owned"):
        PhysicalCloseGuard(engine)
    guard.restore()
    guard.restore()
    engine.dispose()


def test_initiating_error_survives_swallowed_physical_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = sqlite3.connect(":memory:", factory=FaultyConnection)
    process = PrincipalConnectionBudget(limit=1, per_tenant_limit=1)
    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.PROCESS_CONNECTION_CEILING", process)
    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.verify_principal", lambda *_: None)
    engine = make_engine("sqlite://", creator=lambda: raw, poolclass=NullPool)
    provider = PrincipalSessions(
        issue=lambda _: CAP, max_connections=1, factory=lambda _: engine, clock=lambda: NOW
    )
    original = ValueError("initiating refusal")
    try:
        with pytest.raises(ValueError) as caught:
            with provider.open(BINDING):
                raise original
        assert caught.value is original and process.snapshot().active == 1
        assert original.__notes__ == ["database principal cleanup failed; capacity retained"]
    finally:
        sqlite3.Connection.close(raw)


def test_guard_tracks_replacement_dbapi_without_manual_watch() -> None:
    from sbam_api.tenancy.physical_close import PhysicalCloseGuard

    raw_handles: list[FaultyConnection] = []

    def create() -> FaultyConnection:
        raw = sqlite3.connect(":memory:", factory=FaultyConnection)
        raw.close_mode = "normal"
        raw_handles.append(raw)
        return raw

    engine = make_engine("sqlite://", creator=create, poolclass=NullPool)
    guard = PhysicalCloseGuard(engine)
    with engine.connect() as conn:
        conn.exec_driver_sql("SELECT 1")
        assert guard.unclosed_count == 1
        conn.invalidate()
        conn.rollback()
        assert guard.confirmed(raw_handles[0])
        conn.exec_driver_sql("SELECT 1")
        assert len(raw_handles) == 2 and guard.unclosed_count == 1
    assert all(guard.confirmed(raw) for raw in raw_handles) and guard.unclosed_count == 0
    guard.restore()
    engine.dispose()
