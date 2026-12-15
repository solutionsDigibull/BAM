"""Real-Postgres acceptance for `run_per_tenant_scoped` (`api/sbam_api/db/platform_jobs.py`): the
mechanism all 8 of mirror.py's sweep entry points (`start_orphans`, `start_orphan_rebuilds`,
`start_orphan_regenerates`, `resend_orphan_signals`, `resend_orphan_decisions`,
`start_orphan_isatvon_regenerates`, `park_orphan_notes`, `redrive_orphan_new_versions`) now go
through to fix the gap where their candidate queries and compensations ran with no
`worker_tenant_scope` open at all, raising `PrincipalUnavailableError` under `db_routing=on`.

The evidence this file exists for: does the per-tenant loop actually walk every bound tenant and
see THAT tenant's own rows through its own JOB principal -- not just that it no longer raises --
and does one tenant's failure still let the others be swept, with the sweep itself still reporting
failure afterwards (same contract as `sow/approval_relay.py`'s hand-rolled version of this loop,
and `run_per_tenant`'s sync sibling, both already accepted). Reuses the `world` fixture from
`test_platform_jobs_on_postgres.py` (same owned Unix-socket fixture, same seeded tenants A/B each
with one project): no new fixture scaffolding, and real RLS does the tenant-isolation checking,
not a mock.
"""

import asyncio
import uuid

import pytest
from sbam_api.db.platform_jobs import run_per_tenant_scoped
from sbam_api.projects.models import Project
from sqlalchemy import select
from test_platform_jobs_on_postgres import A, B, World, world  # noqa: F401


def test_tsw01_every_bound_tenant_is_swept_and_sees_only_its_own_project(
    world: World,  # noqa: F811
) -> None:
    """The candidate query side of the gap: each tenant's own call must see exactly its own
    project row (RLS), and the sweep's total must count every tenant's row, not just one."""
    seen: dict[uuid.UUID, int] = {}

    async def body() -> int:
        with world.sessions() as session:
            rows = session.scalars(select(Project)).all()
        for row in rows:
            seen[row.tenant_id] = seen.get(row.tenant_id, 0) + 1
        return len(rows)

    total = asyncio.run(run_per_tenant_scoped(world.sessions, "test-sweep", body))

    assert total == 2  # one project per tenant, both counted across the whole sweep
    assert seen == {A: 1, B: 1}  # each tenant's own call saw only its own row, never the other's


def test_tsw02_one_tenants_failure_does_not_stop_the_others_but_the_sweep_still_raises(
    world: World,  # noqa: F811
) -> None:
    """The compensation side of the gap: a synthetic failure while processing tenant A's
    candidate must not prevent tenant B's candidate from being swept in the same pass, but the
    sweep as a whole must still raise afterwards (so the caller retries, not reports success)."""
    seen: list[uuid.UUID] = []

    async def body() -> int:
        with world.sessions() as session:
            rows = session.scalars(select(Project)).all()
        for row in rows:
            seen.append(row.tenant_id)
            if row.tenant_id == A:
                raise RuntimeError("synthetic failure sweeping tenant A's candidate")
        return len(rows)

    with pytest.raises(RuntimeError, match="synthetic failure sweeping tenant A's candidate"):
        asyncio.run(run_per_tenant_scoped(world.sessions, "test-sweep", body))

    assert set(seen) == {A, B}  # B's candidate was still swept despite A's failure


def test_tsw03_unrouted_sessions_run_the_body_once_unscoped() -> None:
    """`db_routing=off` (legacy/tests elsewhere): no `RoutedSessions`, so `job_tenants()` is never
    called and `body()` runs exactly once with no tenant scope forced open."""
    calls = 0

    async def body() -> int:
        nonlocal calls
        calls += 1
        return 7

    legacy = object()  # anything that is not a RoutedSessions

    total = asyncio.run(run_per_tenant_scoped(legacy, "test-sweep", body))  # type: ignore[arg-type]

    assert total == 7
    assert calls == 1
