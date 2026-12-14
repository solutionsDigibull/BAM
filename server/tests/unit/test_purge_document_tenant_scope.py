"""`purge_document` must run inside its tenant's worker scope.

Its input (`PurgeRequest`) carries the tenant nested under `.target`, so TenantScopeInterceptor's
flat `tenant_id` attribute lookup finds none and sets no scope; under fixed-LOGIN routing a session
opened without a scope fails closed. The activity therefore opens the scope itself, from the
verified `req.target.tenant_id` (no contract change).
"""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from sbam_api.db import routing
from sbam_contracts.documents import PurgeOutcome, PurgeRequest, PurgeTarget
from sbam_workers import mirror
from sbam_workers.ingest import purge_activities
from sbam_workers.tenant_scope import tenant_of

TENANT = uuid.uuid4()


def request() -> PurgeRequest:
    target = PurgeTarget(tenant_id=TENANT, project_id=uuid.uuid4(), document_id=uuid.uuid4())
    return PurgeRequest(target=target, as_of=datetime.now(UTC))


class Seen:
    def __init__(self) -> None:
        self.at_session: list[uuid.UUID | None] = []
        self.at_purge: list[uuid.UUID | None] = []


@pytest.fixture
def seen(monkeypatch: pytest.MonkeyPatch) -> Seen:
    seen = Seen()

    class FakeSession:
        def __enter__(self) -> "FakeSession":
            return self

        def __exit__(self, *exc: Any) -> None:
            return None

    def sessions() -> Any:
        def open_session() -> FakeSession:
            seen.at_session.append(routing._WORKER_TENANT.get())  # the scope when it is opened
            return FakeSession()

        return open_session

    def purge(session: Any, target: Any, as_of: Any, ctx: Any) -> PurgeOutcome:
        seen.at_purge.append(routing._WORKER_TENANT.get())
        return PurgeOutcome.PURGED

    monkeypatch.setattr(mirror, "sessions", sessions)
    monkeypatch.setattr(purge_activities.retention, "purge_document", purge)
    monkeypatch.setattr(purge_activities, "_backend", lambda: object())
    monkeypatch.setattr(
        purge_activities.activity, "info", lambda: SimpleNamespace(workflow_run_id="run-1")
    )
    return seen


def test_the_interceptor_cannot_see_a_tenant_nested_under_target() -> None:
    """The root cause, kept visible: no flat tenant_id on the input, so no scope from outside."""
    assert tenant_of((request(),)) is None


def test_purge_document_opens_its_session_and_purges_inside_the_requests_tenant_scope(
    seen: Seen,
) -> None:
    assert purge_activities.purge_document(request()) is PurgeOutcome.PURGED
    assert seen.at_session == [TENANT]
    assert seen.at_purge == [TENANT]


def test_the_scope_is_closed_again_afterwards_and_when_the_purge_raises(
    seen: Seen, monkeypatch: pytest.MonkeyPatch
) -> None:
    purge_activities.purge_document(request())
    assert routing._WORKER_TENANT.get() is None

    def boom(*args: Any) -> PurgeOutcome:
        raise RuntimeError("storage down")

    monkeypatch.setattr(purge_activities.retention, "purge_document", boom)
    with pytest.raises(RuntimeError):
        purge_activities.purge_document(request())
    assert routing._WORKER_TENANT.get() is None


def test_each_request_is_scoped_to_its_own_tenant(seen: Seen) -> None:
    other = PurgeRequest(
        target=PurgeTarget(
            tenant_id=uuid.uuid4(), project_id=uuid.uuid4(), document_id=uuid.uuid4()
        ),
        as_of=datetime.now(UTC),
    )
    purge_activities.purge_document(request())
    purge_activities.purge_document(other)
    assert seen.at_session == [TENANT, other.target.tenant_id]
