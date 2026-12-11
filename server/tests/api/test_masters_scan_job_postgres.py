# ruff: noqa: F811, F401, E501
"""C1-S/W on the routing-ON world: the masters scan activity under the run's job grant (real central authority,
restricted tenant JOB logins, real clamd socket fake, real local storage). Authorize first (journaled), scan with a
persisted verdict, parse + write + DONE in one fenced activity. Revoked between request and scan => the activity
refuses BEFORE clamd; infected => quarantine evidence persists; a retry never writes twice."""

import importlib
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from clamd_fake import FakeClamd
from fixtures import eicar_bytes
from sbam_api.db.routing import RoutedSessions, RoutingMode, worker_tenant_scope
from sbam_api.masters import scans
from sbam_api.storage.factory import make_backend
from sbam_contracts.runs import Run, RunState, SubjectType
from sbam_workers.ingest.masters_scan import ClamdAt, JobAuthority, ScanDeps, scan_and_import
from test_account_approval_joined_postgres import _rows
from test_db_routing_on_postgres import (
    ADMIN_A,
    TENANT_A,
    World,
    _gated,
    world,
)
from test_joined_route_postgres import _enroll, _runtime, _token
from test_masters_import import workbook


@pytest.fixture
def rig(world: World, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    state = world.gated.app.state  # type: ignore[attr-defined]
    state.joined_commands = _runtime(world)
    state.storage = make_backend(state.settings)
    started: list[Any] = []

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
            current_stage="running",
            started_at=now,
            updated_at=now,
        )

    async def client(request: Any) -> object:
        return object()

    monkeypatch.setattr(scans, "start_run", start_run)
    monkeypatch.setattr(
        importlib.import_module("sbam_api.masters.router"), "temporal_client", client
    )
    with FakeClamd() as clamd:
        yield world, state, started, clamd


def _request(world: World, sid: str, data: bytes, key: str) -> tuple[Any, uuid.UUID]:
    _enroll(world, sid)
    token = _token(world, sid)
    res = _gated(
        world, "POST", "/admin/projects", token, json={"name": "M " + uuid.uuid4().hex[:6]}
    )
    assert res.status_code == 201, res.text
    project = uuid.UUID(res.json()["id"])
    up = _gated(
        world,
        "POST",
        "/admin/masters/import",
        token,
        files={"file": ("masters.xlsx", data, "application/octet-stream")},
        data={"mode": "upsert", "project_id": str(project)},
        headers={"idempotency-key": key, "prefer": "respond-async"},
    )
    assert up.status_code == 202, up.text
    return up, project


def _work(world: World, state: Any, clamd: FakeClamd, inp: Any) -> Any:
    sessions = RoutedSessions(world.manager, mode=RoutingMode.ON)
    deps = ScanDeps(
        sessions=sessions,
        storage=state.storage,
        clamd=ClamdAt(clamd.host, clamd.port, 5.0),
        job=JobAuthority(sessions),
    )
    with worker_tenant_scope(TENANT_A):
        return scan_and_import(deps, inp)


def _ops(world: World, scan_id: Any) -> list[str]:
    return [
        r[0]
        for r in _rows(
            world,
            "SELECT o.activity_id FROM sbam.job_operations o JOIN sbam.job_run_grants g ON g.id=o.grant_id WHERE g.temporal_run_id=%s ORDER BY o.created_at",
            str(scan_id),
        )
    ]


def _count(world: World, action: str, scan_id: Any) -> int:
    return int(
        _rows(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND entity_id=%s",
            action,
            str(scan_id),
        )[0][0]
    )


def test_sw01_a_clean_import_runs_authorize_scan_write_under_the_grant_and_stores_one_outcome(
    rig: Any,
) -> None:
    world, state, started, clamd = rig
    up, _ = _request(world, "sw01", workbook(), "key-sw01-0001")
    result = _work(world, state, clamd, started[-1].input)
    assert result.state.value == "DONE", result
    scan_id = up.json()["scan_id"]
    assert _ops(world, scan_id) == ["authorize", "scan", "write"] and clamd.scans == 1
    assert (
        _count(world, "MASTERS_SCAN_VERDICT", scan_id) == 1
        and _count(world, "MASTERS_SCAN_DONE", scan_id) == 1
    )
    again = _work(world, state, clamd, started[-1].input)  # an activity retry after the outcome
    assert (
        again.state.value == "DONE"
        and _count(world, "MASTERS_SCAN_DONE", scan_id) == 1
        and clamd.scans == 1
    )


def test_sw02_an_infected_upload_is_quarantined_with_evidence_and_never_written(rig: Any) -> None:
    world, state, started, clamd = rig
    up, _ = _request(world, "sw02", eicar_bytes(), "key-sw02-0001")
    result = _work(world, state, clamd, started[-1].input)
    scan_id = up.json()["scan_id"]
    assert result.state.value == "FAILED" and result.code.value == "MALWARE"
    assert _ops(world, scan_id) == ["authorize", "scan"]  # no write activity
    assert (
        _rows(world, "SELECT count(*) FROM sbam.audit_log WHERE action='MASTERS_IMPORT_REJECTED'")[
            0
        ][0]
        >= 1
    )  # the evidence committed
    assert (
        _count(world, "MASTERS_SCAN_DONE", scan_id) == 0
        and _count(world, "MASTERS_SCAN_FAILED", scan_id) == 1
    )


def test_sw03_authority_revoked_between_request_and_scan_refuses_before_clamd(rig: Any) -> None:
    world, state, started, clamd = rig
    up, _ = _request(world, "sw03", workbook(), "key-sw03-0001")
    scan_id = up.json()["scan_id"]
    with world.root() as root:  # the origin admin was demoted after the upload was accepted
        root.execute("UPDATE sbam.users SET portal_roles=ARRAY['sbam-fde'] WHERE id=%s", (ADMIN_A,))
    try:
        result = _work(world, state, clamd, started[-1].input)
    finally:
        with world.root() as root:
            root.execute(
                "UPDATE sbam.users SET portal_roles=ARRAY['sbam-admin'] WHERE id=%s", (ADMIN_A,)
            )
    assert result.state.value == "FAILED" and result.code.value == "FORBIDDEN"
    assert (
        clamd.scans == 0 and _ops(world, scan_id) == []
    )  # nothing scanned, no journal slot, nothing written
    assert _count(world, "MASTERS_SCAN_DONE", scan_id) == 0


def test_sw04_a_revoked_grant_stops_the_run_even_with_a_valid_session(rig: Any) -> None:
    world, state, started, clamd = rig
    up, _ = _request(world, "sw04", workbook(), "key-sw04-0001")
    scan_id = up.json()["scan_id"]
    with world.root() as root:
        root.execute(
            "UPDATE sbam.job_run_grants SET revoked_at=now(), revoke_reason='cancelled' WHERE temporal_run_id=%s",
            (scan_id,),
        )
    result = _work(world, state, clamd, started[-1].input)
    assert result.state.value == "FAILED" and result.code.value == "FORBIDDEN" and clamd.scans == 0


def test_sw05_concurrent_activities_of_one_scan_write_once(rig: Any) -> None:
    world, state, started, clamd = rig
    up, _ = _request(world, "sw05", workbook(), "key-sw05-0001")
    scan_id = up.json()["scan_id"]
    out: list[Any] = []
    errors: list[BaseException] = []

    def go() -> None:
        try:
            out.append(_work(world, state, clamd, started[-1].input))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors or all(type(e).__name__ == "ApplicationError" for e in errors), errors
    assert _count(world, "MASTERS_SCAN_DONE", scan_id) == 1
    assert _ops(world, scan_id).count("write") == 1
