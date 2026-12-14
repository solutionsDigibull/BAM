"""`remove_document_knowledge` must read its due versions inside its tenant's worker scope.

Same shape as `ingest.purge_activities.purge_document`: `PurgeRequest` nests the tenant under
`.target`, so TenantScopeInterceptor (flat `tenant_id` lookup) sets no scope, and under fixed-LOGIN
routing a session opened with none fails closed. `_due` opens the scope from `req.target.tenant_id`.
"""

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sbam_api.db import routing
from sbam_contracts.documents import PurgeRequest, PurgeTarget
from sbam_workers.knowledge import purge


def request() -> PurgeRequest:
    target = PurgeTarget(tenant_id=uuid.uuid4(), project_id=uuid.uuid4(), document_id=uuid.uuid4())
    return PurgeRequest(target=target, as_of=datetime.now(UTC))


class Seen:
    def __init__(self) -> None:
        self.at_session: list[uuid.UUID | None] = []
        self.at_due: list[uuid.UUID | None] = []


class FakeSession:
    def __enter__(self) -> "FakeSession":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None


@pytest.fixture
def seen(monkeypatch: pytest.MonkeyPatch) -> Seen:
    seen = Seen()

    def due_versions(session: Any, target: Any, as_of: Any, usage: Any) -> list[uuid.UUID]:
        seen.at_due.append(routing._WORKER_TENANT.get())
        return []  # nothing due: the Cognee adapter is never reached

    monkeypatch.setattr(purge.retention, "due_versions", due_versions)
    return seen


def sessions(seen: Seen) -> Any:
    def open_session() -> FakeSession:
        seen.at_session.append(routing._WORKER_TENANT.get())  # the scope when it is opened
        return FakeSession()

    return open_session


def test_the_due_check_opens_its_session_inside_the_requests_tenant_scope(seen: Seen) -> None:
    req = request()
    assert asyncio.run(purge.remove_knowledge(object(), sessions(seen), req)) == 0  # type: ignore[arg-type]
    assert seen.at_session == [req.target.tenant_id]
    assert seen.at_due == [req.target.tenant_id]


def test_each_request_is_scoped_to_its_own_tenant(seen: Seen) -> None:
    a, b = request(), request()
    for req in (a, b):
        asyncio.run(purge.remove_knowledge(object(), sessions(seen), req))  # type: ignore[arg-type]
    assert seen.at_session == [a.target.tenant_id, b.target.tenant_id]


def test_the_scope_is_closed_afterwards_and_when_the_check_raises(
    seen: Seen, monkeypatch: pytest.MonkeyPatch
) -> None:
    asyncio.run(purge.remove_knowledge(object(), sessions(seen), request()))  # type: ignore[arg-type]
    assert routing._WORKER_TENANT.get() is None

    def boom(*args: Any) -> list[uuid.UUID]:
        raise RuntimeError("db down")

    monkeypatch.setattr(purge.retention, "due_versions", boom)
    with pytest.raises(RuntimeError):
        asyncio.run(purge.remove_knowledge(object(), sessions(seen), request()))  # type: ignore[arg-type]
    assert routing._WORKER_TENANT.get() is None
