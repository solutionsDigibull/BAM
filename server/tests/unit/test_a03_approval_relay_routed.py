"""A-03 routed relay (#1541 backlog item, handover 2026-12-14): `relay_sow_approvals` under
DB_ROUTING=on sweeps every bound tenant through its own JOB principal instead of skipping, the way
`invitation_provisioning_relay`/`intent_relay` already do. One tenant failing never stops the
others, and the first error is re-raised so the Temporal Schedule's retry (and the next tick) tries
again -- the same contract `run_per_tenant` gives the other routed sweeps.

No Postgres needed: `redeliver_pending` itself (the actual delivery logic) is proven in
test_a03_approval_delivery.py and is faked out here so this stays a pure unit test of the per-tenant
loop. The fake calls `sessions()` for real, so it goes through `RoutedSessions.__call__` ->
`_context()` -> the checkout recorder, proving `worker_tenant_scope` actually threads the right
tenant through -- not just that the loop iterates `job_tenants()`.
"""

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sbam_api.db.routing import RoutedSessions, RoutingMode
from sbam_api.tenancy.principal_pools import PoolConfig, PrincipalPoolManager, StaticDirectory
from sbam_api.tenancy.principal_sessions import (
    PrincipalBinding,
    PrincipalPurpose,
    PrincipalUnavailableError,
)
from sbam_workers import mirror
from sbam_workers.sow import approval_relay

T1, T2 = uuid.UUID(int=1), uuid.UUID(int=2)


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[uuid.UUID, PrincipalPurpose]] = []

    def checkout(self, tenant: uuid.UUID, purpose: PrincipalPurpose) -> str:
        self.calls.append((tenant, purpose))
        return f"session-{tenant}"


def routed(recorder: Recorder, *tenants: uuid.UUID) -> RoutedSessions:
    bindings = frozenset(
        PrincipalBinding(
            tenant_id=t,
            login="t_job",
            database="sbam",
            credential_generation=1,
            purpose=PrincipalPurpose.JOB,
        )
        for t in tenants
    )
    manager = PrincipalPoolManager(
        directory=StaticDirectory(lambda: bindings),
        issue=lambda b: (_ for _ in ()).throw(PrincipalUnavailableError("x")),
        config=PoolConfig(),
    )
    sessions = RoutedSessions(manager, mode=RoutingMode.ON)
    manager.checkout = recorder.checkout  # type: ignore[method-assign,assignment]
    return sessions


def test_a03_t14_routed_relay_sweeps_every_bound_tenant_through_its_own_job_principal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = Recorder()
    sessions = routed(recorder, T1, T2)
    seen: list[uuid.UUID] = []

    async def fake_redeliver(s: Any, get_client: Any, as_of: datetime) -> tuple[int, int]:
        s()  # must resolve through worker_tenant_scope -> RoutedSessions.__call__ -> checkout
        seen.append(recorder.calls[-1][0])
        return (1, 0)

    monkeypatch.setattr(mirror, "sessions", lambda: sessions)
    monkeypatch.setattr(approval_relay, "redeliver_pending", fake_redeliver)
    result = asyncio.run(approval_relay.relay_sow_approvals(datetime.now(UTC)))

    assert sorted(seen) == sorted([T1, T2])
    assert recorder.calls == [(t, PrincipalPurpose.JOB) for t in seen]
    assert result.sent == 2 and result.failed == 0 and result.skipped is None


def test_a03_t15_one_tenant_failing_never_stops_the_others_but_is_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = Recorder()
    sessions = routed(recorder, T1, T2)
    seen: list[uuid.UUID] = []

    async def fake_redeliver(s: Any, get_client: Any, as_of: datetime) -> tuple[int, int]:
        s()
        tenant = recorder.calls[-1][0]
        seen.append(tenant)
        if tenant == T1:
            raise RuntimeError("boom")
        return (1, 0)

    monkeypatch.setattr(mirror, "sessions", lambda: sessions)
    monkeypatch.setattr(approval_relay, "redeliver_pending", fake_redeliver)
    with pytest.raises(RuntimeError, match="boom"):
        asyncio.run(approval_relay.relay_sow_approvals(datetime.now(UTC)))

    # both tenants were still attempted: the failure never stopped the sweep
    assert sorted(seen) == sorted([T1, T2])


def test_a03_t16_no_bound_tenants_is_a_clean_no_op(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = Recorder()
    sessions = routed(recorder)  # no bindings at all

    async def fake_redeliver(s: Any, get_client: Any, as_of: datetime) -> tuple[int, int]:
        raise AssertionError("must not be called: there is nothing to sweep")

    monkeypatch.setattr(mirror, "sessions", lambda: sessions)
    monkeypatch.setattr(approval_relay, "redeliver_pending", fake_redeliver)
    result = asyncio.run(approval_relay.relay_sow_approvals(datetime.now(UTC)))

    assert result == approval_relay.RelayResult(sent=0, failed=0, skipped=None)
