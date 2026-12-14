"""Synthetic creator failures; no network, PostgreSQL or real credentials."""

import asyncio
import sqlite3
from typing import Any

import pytest
from sbam_api.tenancy.connection_budget import (
    ConnectionBudgetExceededError,
    PrincipalConnectionBudget,
)
from sbam_api.tenancy.principal_sessions import PrincipalUnavailableError
from test_principal_pools_creator_faults import BINDING, Handle, manager


@pytest.mark.parametrize("phase", ["issuer", "connector"])
@pytest.mark.parametrize(
    "error_type", [OSError, PrincipalUnavailableError, ConnectionBudgetExceededError]
)
def test_preconnect_failure_releases_both_admissions_and_redacts(
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
    error_type: type[Exception],
) -> None:
    process = PrincipalConnectionBudget(limit=2, per_tenant_limit=2)
    monkeypatch.setattr("sbam_api.tenancy.principal_pools.PROCESS_CONNECTION_CEILING", process)
    handles: list[Handle] = []
    pools, shared = manager(handles)
    pool = pools._make(BINDING)

    def fail(_: Any) -> Any:
        raise error_type("synthetic-private-creator-detail")

    if phase == "issuer":
        pools.issue = fail
    else:
        pools._connect = fail
    with pytest.raises(PrincipalUnavailableError) as caught:
        pools._dial(pool)
    assert "private" not in str(caught.value)
    assert caught.value.__context__ is None
    assert not handles and not pool.sockets and not pool.uncertain
    assert process.snapshot().active == shared.snapshot().active == 0
    pool.engine.dispose()


@pytest.mark.parametrize(
    "error_type", [OSError, PrincipalUnavailableError, ConnectionBudgetExceededError]
)
@pytest.mark.parametrize("close_fails", [False, True])
def test_every_postconnect_error_uses_checked_physical_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    error_type: type[Exception],
    close_fails: bool,
) -> None:
    process = PrincipalConnectionBudget(limit=2, per_tenant_limit=2)
    monkeypatch.setattr("sbam_api.tenancy.principal_pools.PROCESS_CONNECTION_CEILING", process)
    handles: list[Handle] = []
    pools, shared = manager(handles)
    pool = pools._make(BINDING)

    class FaultHandle(Handle):
        @property
        def prepare_threshold(self) -> None:
            return None

        @prepare_threshold.setter
        def prepare_threshold(self, value: object) -> None:
            raise error_type("synthetic-private-postconnect-detail")

    raw = FaultHandle(":memory:")
    raw.refuse_close = close_fails
    pools._connect = lambda _: raw
    try:
        with pytest.raises(PrincipalUnavailableError) as caught:
            pools._dial(pool)
        assert "private" not in str(caught.value) and caught.value.__context__ is None
        if close_fails:
            assert raw.execute("SELECT 1").fetchone() == (1,)
            assert process.snapshot().active == shared.snapshot().active == 1
            assert len(pool.uncertain) == 1
        else:
            with pytest.raises(sqlite3.ProgrammingError):
                raw.execute("SELECT 1")
            assert process.snapshot().active == shared.snapshot().active == 0
            assert not pool.sockets and not pool.uncertain
    finally:
        sqlite3.Connection.close(raw)
        pool.engine.dispose()


def test_creator_cancellation_preserves_primary_and_reclaims_preconnect_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = PrincipalConnectionBudget(limit=2, per_tenant_limit=2)
    monkeypatch.setattr("sbam_api.tenancy.principal_pools.PROCESS_CONNECTION_CEILING", process)
    pools, shared = manager([])
    pool = pools._make(BINDING)
    primary = asyncio.CancelledError()

    def cancel(_: Any) -> Any:
        raise primary

    pools.issue = cancel
    with pytest.raises(asyncio.CancelledError) as caught:
        pools._dial(pool)
    assert caught.value is primary
    assert process.snapshot().active == shared.snapshot().active == 0
    pool.engine.dispose()


@pytest.mark.parametrize("close_fails", [False, True])
def test_postconnect_cancellation_preserves_primary_and_physical_accounting(
    monkeypatch: pytest.MonkeyPatch,
    close_fails: bool,
) -> None:
    process = PrincipalConnectionBudget(limit=2, per_tenant_limit=2)
    monkeypatch.setattr("sbam_api.tenancy.principal_pools.PROCESS_CONNECTION_CEILING", process)
    pools, shared = manager([])
    pool = pools._make(BINDING)
    primary = asyncio.CancelledError()

    class CancelHandle(Handle):
        @property
        def prepare_threshold(self) -> None:
            return None

        @prepare_threshold.setter
        def prepare_threshold(self, value: object) -> None:
            raise primary

    raw = CancelHandle(":memory:")
    raw.refuse_close = close_fails
    pools._connect = lambda _: raw
    try:
        with pytest.raises(asyncio.CancelledError) as caught:
            pools._dial(pool)
        assert caught.value is primary
        assert process.snapshot().active == shared.snapshot().active == int(close_fails)
        if close_fails:
            assert raw.execute("SELECT 1").fetchone() == (1,)
            assert primary.__notes__ == ["database creator cleanup uncertain; capacity retained"]
        else:
            with pytest.raises(sqlite3.ProgrammingError):
                raw.execute("SELECT 1")
    finally:
        sqlite3.Connection.close(raw)
        pool.engine.dispose()
