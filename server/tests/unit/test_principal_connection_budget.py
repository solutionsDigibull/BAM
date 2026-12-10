"""Shared budget linearization, tenant fairness, failure cleanup and provider integration."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from sbam_api.db.session import make_engine
from sbam_api.tenancy.connection_budget import (
    PROCESS_CONNECTION_CEILING,
    ConnectionBudgetExceededError,
    PrincipalConnectionBudget,
)
from sbam_api.tenancy.principal_sessions import (
    PrincipalBinding,
    PrincipalCapability,
    PrincipalSessions,
    PrincipalUnavailableError,
)
from test_tenant_principal_sessions import BINDING, CAP, NOW


@pytest.mark.parametrize("limit,tenant", [(0, 1), (33, 1), (True, 1), (2, 3), (2, 0), (2, True)])
def test_budget_t01_invalid_allocations_refuse(limit: int, tenant: int) -> None:
    with pytest.raises(ValueError):
        PrincipalConnectionBudget(limit=limit, per_tenant_limit=tenant)


def test_budget_t02_same_tenant_ceiling_preserves_other_tenant_slot() -> None:
    budget = PrincipalConnectionBudget(limit=2, per_tenant_limit=1)
    with budget.admit(BINDING.tenant_id):
        with pytest.raises(ConnectionBudgetExceededError):
            with budget.admit(BINDING.tenant_id):
                pytest.fail("tenant cap exceeded")
        with budget.admit(uuid.UUID(int=2)):
            assert budget.snapshot().active == 2
    assert budget.snapshot().active == budget.snapshot().active_tenants == 0


def test_budget_t03_concurrent_admission_never_exceeds_shared_limit() -> None:
    budget = PrincipalConnectionBudget(limit=3, per_tenant_limit=1)
    start = threading.Barrier(13)
    finish = threading.Event()
    admitted = []
    refused = []
    lock = threading.Lock()

    def worker(index: int) -> None:
        start.wait(timeout=3)
        try:
            with budget.admit(uuid.UUID(int=index + 1)):
                with lock:
                    admitted.append(index)
                assert finish.wait(timeout=3)
        except ConnectionBudgetExceededError:
            with lock:
                refused.append(index)

    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [pool.submit(worker, n) for n in range(12)]
        start.wait(timeout=3)
        # A condition-free bounded loop waits for all decisions, not arbitrary sleep for proof.
        import time

        deadline = time.monotonic() + 2
        try:
            while time.monotonic() < deadline:
                with lock:
                    if len(admitted) + len(refused) == 12:
                        break
                time.sleep(0.001)
            assert len(admitted) == 3 and len(refused) == 9
            assert budget.snapshot().active == 3
        finally:
            finish.set()
        for future in futures:
            future.result(timeout=3)
    assert budget.snapshot().active == 0


def test_budget_t04_exception_cleans_tenant_registry() -> None:
    budget = PrincipalConnectionBudget(limit=1, per_tenant_limit=1)
    with pytest.raises(RuntimeError, match="work failed"):
        with budget.admit(BINDING.tenant_id):
            raise RuntimeError("work failed")
    assert budget.snapshot().active_tenants == 0


def test_budget_t05_forked_budget_refuses_before_inherited_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    budget = PrincipalConnectionBudget(limit=1, per_tenant_limit=1)
    monkeypatch.setattr("sbam_api.tenancy.connection_budget.os.getpid", lambda: -1)
    with pytest.raises(ConnectionBudgetExceededError, match="fork"):
        with budget.admit(BINDING.tenant_id):
            pytest.fail("copied budget must not admit")


def test_budget_t06_two_providers_share_admission_before_credential_issue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.verify_principal", lambda *_: None)
    budget = PrincipalConnectionBudget(limit=1, per_tenant_limit=1)
    calls = []

    def issue(_: PrincipalBinding) -> PrincipalCapability:
        calls.append(1)
        return CAP

    a = PrincipalSessions(
        issue=lambda _: CAP,
        max_connections=1,
        shared_budget=budget,
        factory=lambda _: make_engine("sqlite://"),
        clock=lambda: NOW,
    )
    b = PrincipalSessions(
        issue=issue,
        max_connections=1,
        shared_budget=budget,
        factory=lambda _: make_engine("sqlite://"),
        clock=lambda: NOW,
    )
    with a.open(BINDING):
        with pytest.raises(PrincipalUnavailableError, match="budget"):
            with b.open(BINDING):
                pytest.fail("new provider cannot evade common allocation")
        assert calls == []
    with b.open(BINDING):
        assert calls == [1]
    assert budget.snapshot().active == 0
    assert PROCESS_CONNECTION_CEILING.snapshot().active == 0


def test_budget_t07_issuer_failure_releases_both_shared_and_process_budget() -> None:
    budget = PrincipalConnectionBudget(limit=1, per_tenant_limit=1)

    def issue(_: PrincipalBinding) -> PrincipalCapability:
        raise RuntimeError("issuer unavailable")

    service = PrincipalSessions(issue=issue, max_connections=1, shared_budget=budget)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="issuer"):
            with service.open(replace(BINDING)):
                pytest.fail("must not yield")
    assert budget.snapshot().active == 0
    assert PROCESS_CONNECTION_CEILING.snapshot().active == 0


def test_budget_t08_distinct_allocations_cannot_evade_process_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import ExitStack

    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.verify_principal", lambda *_: None)
    service = PrincipalSessions(
        issue=lambda _: CAP,
        max_connections=32,
        factory=lambda _: make_engine("sqlite://"),
        clock=lambda: NOW,
    )
    other = PrincipalSessions(
        issue=lambda _: CAP,
        max_connections=32,
        factory=lambda _: make_engine("sqlite://"),
        clock=lambda: NOW,
    )
    with ExitStack() as stack:
        for _ in range(32):
            stack.enter_context(service.open(BINDING))
        assert PROCESS_CONNECTION_CEILING.snapshot().active == 32
        with pytest.raises(PrincipalUnavailableError, match="budget"):
            with other.open(BINDING):
                pytest.fail("separate provider allocation cannot exceed process ceiling")
    assert PROCESS_CONNECTION_CEILING.snapshot().active == 0
