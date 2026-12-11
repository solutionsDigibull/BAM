# ruff: noqa: F811, F401, E501
"""C3 on the routing-ON world: the export request is a joined command (frozen check + job grant + intent BEFORE any
run), the activity runs under the run's grant (authorize first, then one fenced export). Collection and packaging are
stubbed (their content is proven elsewhere); everything about AUTHORITY is real: central authority, restricted logins,
job grant, journal, artifact index, EXPORTED row."""

import hashlib
import importlib
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sbam_api.db.routing import RoutedSessions, RoutingMode, worker_tenant_scope
from sbam_api.storage.factory import make_backend
from sbam_contracts.exports import ExportInput, export_workflow_id
from sbam_contracts.runs import Run, RunState, SubjectType
from sbam_workers.exports import activities as export_activities
from sbam_workers.exports.activities import ExportSteps
from sbam_workers.exports.collect import Collected
from sbam_workers.exports.package import PackageInfo
from temporalio.exceptions import ApplicationError
from test_account_approval_joined_postgres import _rows
from test_db_routing_on_postgres import (
    ADMIN_A,
    TENANT_A,
    World,
    _gated,
    world,
)
from test_joined_route_postgres import _enroll, _runtime, _token

VERSION = "1.0.0"
FDE = uuid.uuid4()


@pytest.fixture
def rig(world: World, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    state = world.gated.app.state  # type: ignore[attr-defined]
    state.joined_commands = _runtime(world)
    state.storage = make_backend(state.settings)
    started: list[Any] = []
    workflow = uuid.uuid4()
    service = importlib.import_module("sbam_api.exports.service")
    router = importlib.import_module("sbam_api.exports.router")
    frozen: dict[str, Any] = {"ok": True}

    def frozen_version(session: Any, ctx: Any, wid: Any, version: str) -> None:
        if not frozen["ok"]:
            raise service.not_exportable(version, "DRAFT")

    async def start_run(client: Any, sessions: Any, spec: Any) -> Run:
        started.append(spec)
        now = datetime.now(UTC)
        return Run(
            id=uuid.uuid4(),
            temporal_workflow_id=spec.workflow_id,
            temporal_run_id="r1",
            type=spec.workflow,
            subject_type=SubjectType.PROJECT,
            subject_id=spec.subject_id,
            state=RunState.RUNNING,
            current_stage="export",
            started_at=now,
            updated_at=now,
        )

    async def client(request: Any) -> object:
        return object()

    monkeypatch.setattr(service, "frozen_version", frozen_version)
    monkeypatch.setattr(service, "start_run", start_run)
    monkeypatch.setattr(router, "temporal_client", client)
    yield world, state, started, workflow, frozen


def _fde_project(world: World) -> tuple[uuid.UUID, str]:
    _enroll(world, "c3admin")
    res = _gated(
        world,
        "POST",
        "/admin/projects",
        _token(world, "c3admin"),
        json={"name": "X " + uuid.uuid4().hex[:6]},
    )
    assert res.status_code == 201, res.text
    project = uuid.UUID(res.json()["id"])
    fde = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) VALUES(%s,%s,%s,'{sbam-fde}','ACTIVE',1)",
            (fde, TENANT_A, str(fde)),
        )
        root.execute(
            "INSERT INTO sbam.project_members(id,tenant_id,project_id,user_id,role,row_version) VALUES(gen_random_uuid(),%s,%s,%s,'FDE',1)",
            (TENANT_A, project, fde),
        )
    sid = "c3fde-" + uuid.uuid4().hex[:6]
    token = world.realm.token(
        fde,
        tenant_id=[str(TENANT_A)],
        sid=sid,
        auth_time=int(datetime.now(UTC).timestamp()),
        azp="sbam-fde",
        acr="2",
        email="f@example.test",
        email_verified=True,
        realm_access={"roles": ["sbam-fde"]},
    )
    assert _gated(world, "GET", "/me", token).status_code == 200  # enrolls the FDE's session
    return project, token


def _export(world: World, project: uuid.UUID, workflow: uuid.UUID, token: str, key: str) -> Any:
    return _gated(
        world,
        "POST",
        f"/projects/{project}/workflows/{workflow}/versions/{VERSION}/export",
        token,
        headers={"idempotency-key": key},
    )


def _count(world: World, sql: str, *args: Any) -> int:
    return int(_rows(world, sql, *args)[0][0])


def test_c3r01_an_unauthorized_or_unfrozen_request_creates_no_grant_intent_or_run(rig: Any) -> None:
    world, _state, started, workflow, frozen = rig
    project, token = _fde_project(world)
    base = (
        _count(
            world,
            "SELECT count(*) FROM sbam.job_run_grants WHERE temporal_workflow_id LIKE 'export-%%'",
        ),
        _count(world, "SELECT count(*) FROM sbam.audit_log WHERE action='EXPORT_REQUESTED'"),
    )
    frozen["ok"] = False  # a version that is not frozen: refused inside the authorized command
    res = _export(world, project, workflow, token, str(uuid.uuid4()))
    assert res.status_code == 409 and res.json()["code"] == "NOT_FROZEN"
    frozen["ok"] = True
    other = uuid.uuid4()  # an FDE who is not assigned to the project: the one 404
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) VALUES(%s,%s,%s,'{sbam-fde}','ACTIVE',1)",
            (other, TENANT_A, str(other)),
        )
    stranger = world.realm.token(
        other,
        tenant_id=[str(TENANT_A)],
        sid="c3s-" + uuid.uuid4().hex[:6],
        auth_time=int(datetime.now(UTC).timestamp()),
        azp="sbam-fde",
        acr="2",
        email="s@example.test",
        email_verified=True,
        realm_access={"roles": ["sbam-fde"]},
    )
    assert _gated(world, "GET", "/me", stranger).status_code == 200
    assert _export(world, project, workflow, stranger, str(uuid.uuid4())).status_code == 404
    now = (
        _count(
            world,
            "SELECT count(*) FROM sbam.job_run_grants WHERE temporal_workflow_id LIKE 'export-%%'",
        ),
        _count(world, "SELECT count(*) FROM sbam.audit_log WHERE action='EXPORT_REQUESTED'"),
    )
    assert now == base and started == []


def test_c3r02_an_authorized_request_creates_grant_and_intent_then_one_run_and_a_replay_adds_nothing(
    rig: Any,
) -> None:
    world, _state, started, workflow, _frozen = rig
    project, token = _fde_project(world)
    key = str(uuid.uuid4())
    before = _count(
        world,
        "SELECT count(*) FROM sbam.job_run_grants WHERE temporal_workflow_id LIKE 'export-%%'",
    )
    res = _export(world, project, workflow, token, key)
    assert res.status_code == 202, res.text
    assert len(started) == 1
    [(cls, proj)] = _rows(
        world,
        "SELECT authority_class, project_id FROM sbam.job_run_grants WHERE temporal_workflow_id=%s",
        started[0].workflow_id,
    )
    assert (cls, proj) == ("USER_ATTRIBUTED", project)
    assert (
        _count(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='EXPORT_REQUESTED' AND entity_id=%s",
            str(workflow),
        )
        >= 1
    )
    again = _export(world, project, workflow, token, key)
    assert again.status_code == 202
    assert (
        _count(
            world,
            "SELECT count(*) FROM sbam.job_run_grants WHERE temporal_workflow_id LIKE 'export-%%'",
        )
        == before + 1
    )


def _input(project: uuid.UUID, workflow: uuid.UUID, run: uuid.UUID) -> ExportInput:
    return ExportInput(
        tenant_id=TENANT_A,
        project_id=project,
        run_id=run,
        correlation_id=str(uuid.uuid4()),
        workflow_id=workflow,
        version=VERSION,
        actor_id=str(ADMIN_A),
    )


def _steps(
    world: World, state: Any, monkeypatch: pytest.MonkeyPatch, calls: list[str]
) -> ExportSteps:
    def collect(session: Any, ctx: Any, wid: Any, version: str, storage: Any) -> Collected:
        calls.append("collect")
        return Collected()

    def write_package(entries: Any, sink: Any) -> PackageInfo:
        sink.write(b"PK-zip-bytes")
        sink.flush()
        return PackageInfo(
            hashlib.sha256(b"PK-zip-bytes").hexdigest(), 12, ("a", "CHECKSUMS.sha256")
        )

    monkeypatch.setattr(export_activities, "collect", collect)
    monkeypatch.setattr(export_activities, "read_back", lambda storage, files: None)
    monkeypatch.setattr(export_activities, "write_package", write_package)
    sessions = RoutedSessions(world.manager, mode=RoutingMode.ON)
    return ExportSteps(sessions, state.storage, job=sessions)


def _grant(world: World, project: uuid.UUID, run: uuid.UUID) -> None:
    from sbam_api.core.job_grants import create_user_attributed_grant
    from sbam_api.tenancy.principal_sessions import PrincipalPurpose

    sessions = RoutedSessions(world.manager, mode=RoutingMode.ON)
    session = sessions.for_tenant(TENANT_A, PrincipalPurpose.COMMAND)
    try:
        create_user_attributed_grant(
            session, project, export_workflow_id(run), str(run), ADMIN_A, 1800
        )
        session.commit()
    finally:
        session.close()


def test_c3s01_the_activity_authorizes_first_then_exports_once_under_the_grant(
    rig: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, state, _started, workflow, _frozen = rig
    project, _ = _fde_project(world)
    run = uuid.uuid4()
    _grant(world, project, run)
    calls: list[str] = []
    steps = _steps(world, state, monkeypatch, calls)
    with worker_tenant_scope(TENANT_A):
        result = steps.run(_input(project, workflow, run))
        again = steps.run(_input(project, workflow, run))  # a retry after the outcome
    assert result.entries == 2 and again == result and calls == ["collect"]
    ops = [
        r[0]
        for r in _rows(
            world,
            "SELECT o.activity_id FROM sbam.job_operations o JOIN sbam.job_run_grants g ON g.id=o.grant_id WHERE g.temporal_run_id=%s ORDER BY o.created_at",
            str(run),
        )
    ]
    assert ops == ["authorize", "export"]
    assert (
        _count(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='EXPORTED' AND entity_id=%s",
            str(workflow),
        )
        == 1
    )
    assert (
        _count(
            world, "SELECT count(*) FROM sbam.artifacts WHERE storage_key=%s", result.storage_key
        )
        == 1
    )


def test_c3s02_a_revoked_run_collects_and_stores_nothing(
    rig: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, state, _started, workflow, _frozen = rig
    project, _ = _fde_project(world)
    run = uuid.uuid4()
    _grant(world, project, run)
    with world.root() as root:
        root.execute(
            "UPDATE sbam.job_run_grants SET revoked_at=now(), revoke_reason='cancelled' WHERE temporal_run_id=%s",
            (str(run),),
        )
    calls: list[str] = []
    steps = _steps(world, state, monkeypatch, calls)
    with worker_tenant_scope(TENANT_A), pytest.raises(ApplicationError) as refused:
        steps.run(_input(project, workflow, run))
    assert refused.value.type == "ExportRefused" and refused.value.non_retryable
    assert (
        calls == []
        and _count(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='EXPORTED' AND entity_id=%s",
            str(workflow),
        )
        == 0
    )


def test_c3s03_a_hash_mismatch_commits_its_alert_and_writes_no_artifact(
    rig: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sbam_api.versioning.freezer import HashMismatch

    world, state, _started, workflow, _frozen = rig
    project, _ = _fde_project(world)
    run = uuid.uuid4()
    _grant(world, project, run)
    calls: list[str] = []
    steps = _steps(world, state, monkeypatch, calls)

    def mismatch(storage: Any, files: Any) -> None:
        raise HashMismatch("file x differs")

    monkeypatch.setattr(export_activities, "read_back", mismatch)
    with worker_tenant_scope(TENANT_A), pytest.raises(ApplicationError) as err:
        steps.run(_input(project, workflow, run))
    assert err.value.type == "HashMismatch" and err.value.non_retryable
    assert (
        _count(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='EXPORT_HASH_MISMATCH' AND entity_id=%s AND idempotency_key=%s",
            str(workflow),
            f"EXPORT_HASH_MISMATCH:{run}",
        )
        == 1
    )  # THIS run's alert committed (scoped to this workflow and run)
    assert (
        _count(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='EXPORTED' AND entity_id=%s",
            str(workflow),
        )
        == 0
    )
