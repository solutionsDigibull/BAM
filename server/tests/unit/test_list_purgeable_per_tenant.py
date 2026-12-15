"""`list_purgeable_documents` asks every bound tenant through that tenant's own session.

It is a platform job (no tenant of its own). Under fixed-LOGIN routing there is no cross-tenant
session, so one unscoped `due_for_purge` call raised PrincipalUnavailableError. It now runs once per
bound tenant (`run_per_tenant`) and merges: by document id, capped at LIST_LIMIT. Real RLS isolation
is proved on Postgres in tests/api/test_list_purgeable_postgres.py; these use fakes.
"""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from sbam_api.db import platform_jobs
from sbam_contracts.documents import PurgeTarget
from sbam_workers import mirror
from sbam_workers.ingest import purge_activities as pa

AS_OF = datetime(2026, 12, 15, tzinfo=UTC)


def doc(tenant: uuid.UUID, n: int) -> Any:
    return SimpleNamespace(tenant_id=tenant, project_id=uuid.UUID(int=1), id=uuid.UUID(int=n))


def target(tenant: uuid.UUID, n: int) -> PurgeTarget:
    return PurgeTarget(tenant_id=tenant, project_id=uuid.UUID(int=1), document_id=uuid.UUID(int=n))


class Rig:
    """Two tenants, each with its own session object and its own rows; records every call."""

    def __init__(self, rows: dict[uuid.UUID, list[Any]]) -> None:
        self.rows = rows
        self.sessions = {t: object() for t in rows}
        self.calls: list[tuple[object, int, list[uuid.UUID]]] = []

    def for_each(self, sessions: Any, reason: str) -> Any:
        yield from self.sessions.items()

    def due(self, session: Any, as_of: Any, limit: int, exclude: Any = ()) -> list[Any]:
        self.calls.append((session, limit, list(exclude)))
        tenant = next(t for t, s in self.sessions.items() if s is session)
        return self.rows[tenant][:limit]  # a tenant's session only ever returns that tenant's rows


@pytest.fixture
def rig_for(monkeypatch: pytest.MonkeyPatch) -> Any:
    # Not a real activity execution: activity.info() raises, so _mint_purge_grant's own Bar-2
    # grant-minting (covered on real PG by test_purge_document_fenced_postgres.py) skips quietly.
    def install(rows: dict[uuid.UUID, list[Any]]) -> Rig:
        rig = Rig(rows)
        monkeypatch.setattr(platform_jobs, "for_each_tenant", rig.for_each)
        monkeypatch.setattr(pa, "due_for_purge", rig.due)
        return rig

    return install


def test_every_tenant_is_asked_through_its_own_session_and_the_lists_are_combined(
    rig_for: Any,
) -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    rig = rig_for({a: [doc(a, 5), doc(a, 1)], b: [doc(b, 3)]})
    found = pa.list_due_targets(object(), AS_OF, [])  # type: ignore[arg-type]
    assert [t.document_id.int for t in found] == [1, 3, 5]  # merged, ordered by document id
    assert {(t.tenant_id, t.document_id.int) for t in found} == {(a, 1), (a, 5), (b, 3)}
    assert [c[0] for c in rig.calls] == [rig.sessions[a], rig.sessions[b]]  # one call per tenant


def test_the_exclusion_list_and_limit_reach_every_tenants_query(rig_for: Any) -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    rig = rig_for({a: [], b: []})
    skip = uuid.uuid4()
    pa.list_due_targets(object(), AS_OF, [str(skip)])  # type: ignore[arg-type]
    assert [(limit, ex) for _, limit, ex in rig.calls] == [(pa.LIST_LIMIT, [skip])] * 2


def test_the_combined_list_is_capped_at_the_limit_smallest_ids_first(rig_for: Any) -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    rig_for(
        {
            a: [doc(a, n) for n in range(2, 2 + pa.LIST_LIMIT, 2)],  # evens
            b: [doc(b, n) for n in range(1, 1 + pa.LIST_LIMIT, 2)],  # odds
        }
    )
    found = pa.list_due_targets(object(), AS_OF, [])  # type: ignore[arg-type]
    assert len(found) == pa.LIST_LIMIT
    assert [t.document_id.int for t in found] == sorted(t.document_id.int for t in found)
    assert {t.tenant_id for t in found} == {a, b}  # both tenants are represented, not just one


def test_no_candidates_is_an_empty_list_not_an_error(rig_for: Any) -> None:
    a = uuid.uuid4()
    rig_for({a: []})
    assert pa.list_due_targets(object(), AS_OF, []) == []  # type: ignore[arg-type]


def test_one_tenants_failure_does_not_stop_the_others_but_the_listing_raises(
    rig_for: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = uuid.uuid4(), uuid.uuid4()
    rig = rig_for({a: [doc(a, 1)], b: [doc(b, 2)]})

    def due(session: Any, as_of: Any, limit: int, exclude: Any = ()) -> list[Any]:
        if session is rig.sessions[a]:
            raise RuntimeError("tenant a down")
        return list(rig.rows[b])

    monkeypatch.setattr(pa, "due_for_purge", due)
    with pytest.raises(RuntimeError, match="tenant a down"):
        pa.list_due_targets(object(), AS_OF, [])  # type: ignore[arg-type]


def test_the_activity_lists_through_the_worker_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}
    marker = object()
    monkeypatch.setattr(mirror, "sessions", lambda: marker)

    def fake(sessions: Any, as_of: Any, exclude: Any, round: int) -> list[PurgeTarget]:
        seen.update(sessions=sessions, exclude=exclude, round=round)
        return []

    monkeypatch.setattr(pa, "list_due_targets", fake)
    assert pa.list_purgeable_documents(AS_OF, ["x"], 3) == []
    assert seen == {"sessions": marker, "exclude": ["x"], "round": 3}
