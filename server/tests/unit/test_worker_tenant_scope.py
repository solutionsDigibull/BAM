"""Worker routing scope: tenant from the activity input, purpose JOB, never tenantless."""

import uuid
from types import SimpleNamespace

import pytest
from sbam_api.db.routing import RoutedSessions, RoutingMode, worker_tenant_scope
from sbam_api.tenancy.principal_pools import PoolConfig, PrincipalPoolManager, StaticDirectory
from sbam_api.tenancy.principal_sessions import PrincipalPurpose, PrincipalUnavailableError
from sbam_workers.tenant_scope import scoped, tenant_of

T1, T2 = uuid.uuid4(), uuid.uuid4()


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[uuid.UUID, PrincipalPurpose]] = []

    def checkout(self, tenant: uuid.UUID, purpose: PrincipalPurpose) -> str:
        self.calls.append((tenant, purpose))
        return "session"


def routed(recorder: Recorder) -> RoutedSessions:
    manager = PrincipalPoolManager(
        directory=StaticDirectory(lambda: frozenset()),
        issue=lambda b: (_ for _ in ()).throw(PrincipalUnavailableError("x")),
        config=PoolConfig(),
    )
    sessions = RoutedSessions(manager, mode=RoutingMode.ON)
    manager.checkout = recorder.checkout  # type: ignore[method-assign,assignment]
    return sessions


def test_tenant_comes_only_from_a_single_consistent_activity_argument() -> None:
    assert tenant_of([SimpleNamespace(tenant_id=T1), "x", 3]) == T1
    assert tenant_of([SimpleNamespace(tenant_id=T1), SimpleNamespace(tenant_id=T1)]) == T1
    assert tenant_of([SimpleNamespace(tenant_id=T1), SimpleNamespace(tenant_id=T2)]) is None
    assert tenant_of([SimpleNamespace(tenant_id="not-a-uuid"), SimpleNamespace()]) is None
    assert tenant_of([]) is None


def test_scoped_worker_access_uses_the_tenant_job_principal_and_nothing_else() -> None:
    recorder = Recorder()
    sessions = routed(recorder)
    with scoped([SimpleNamespace(tenant_id=T1)]):
        assert str(sessions()) == "session"
    assert recorder.calls == [(T1, PrincipalPurpose.JOB)]


def test_an_unscoped_worker_has_no_database_and_scope_does_not_leak() -> None:
    recorder = Recorder()
    sessions = routed(recorder)
    with pytest.raises(PrincipalUnavailableError):
        sessions()  # no request, no activity tenant: closed
    with scoped([SimpleNamespace(tenant_id=T1)]):
        pass
    with pytest.raises(PrincipalUnavailableError):
        sessions()  # the scope ended with the activity
    with scoped([SimpleNamespace()]):  # an activity input without a tenant gets nothing
        with pytest.raises(PrincipalUnavailableError):
            sessions()
    assert recorder.calls == []


def test_scope_refuses_a_null_or_zero_tenant() -> None:
    for bad in (None, uuid.UUID(int=0)):
        with pytest.raises(PrincipalUnavailableError), worker_tenant_scope(bad):  # type: ignore[arg-type]
            pass
