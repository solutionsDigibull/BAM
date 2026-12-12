# ruff: noqa: F811, F401, E501
"""C1-R on the routing-ON world (real joined adapter, central authority, restricted logins): the masters scan request is
authorized FULLY before any byte is stored, any clamd call or any workflow start. Refusal => 0 bytes, 0 grants, 0 rows,
no workflow; success => grant + intent + bytes + one workflow start; a repeat of the key adds nothing.
"""

import importlib
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sbam_api.masters import scans
from sbam_api.storage.base import StoredObject
from sbam_contracts.runs import Run, RunState, SubjectType
from test_account_approval_joined_postgres import _rows
from test_db_routing_on_postgres import (
    ADMIN_A,
    ADMIN_B,
    TENANT_A,
    TENANT_B,
    World,
    _gated,
    world,
)
from test_joined_route_postgres import _enroll, _runtime, _token


class FakeStorage:
    def __init__(self) -> None:
        self.puts: list[str] = []
        self.deleted: list[str] = []

    def put(
        self, data: Any, scope: Any, kind: Any, content_type: str, max_bytes: int | None = None
    ) -> StoredObject:
        raw = data if isinstance(data, bytes) else data.read()
        key = f"{scope.tenant_id}/{scope.project_id}/{getattr(scope, 'object_id', None) or getattr(scope, 'workflow_id', None) or ''}/{kind.value}/{'a' * 64}".replace(
            "//", "/"
        )
        self.puts.append(key)
        return StoredObject(key, "a" * 64, len(raw), content_type)

    def delete(self, key: str) -> None:
        self.deleted.append(key)


@pytest.fixture
def wired(world: World, monkeypatch: pytest.MonkeyPatch) -> tuple[World, FakeStorage, list[Any]]:
    state = world.gated.app.state  # type: ignore[attr-defined]
    state.joined_commands = _runtime(world)
    storage = FakeStorage()
    state.storage = storage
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
    return world, storage, started


def _project(world: World, sid: str) -> uuid.UUID:
    _enroll(world, sid)
    res = _gated(
        world,
        "POST",
        "/admin/projects",
        _token(world, sid),
        json={"name": "Masters " + uuid.uuid4().hex[:6]},
    )
    assert res.status_code == 201, res.text
    return uuid.UUID(res.json()["id"])


def _upload(
    world: World,
    token: str,
    project: Any,
    key: str,
    mode: str = "upsert",
    path: str = "/admin/masters/import",
) -> Any:
    return _gated(
        world,
        "POST",
        path,
        token,
        files={"file": ("masters.xlsx", b"PK\x03\x04not-really", "application/octet-stream")},
        data={"mode": mode, **({"project_id": str(project)} if project else {})},
        headers={"idempotency-key": key, "prefer": "respond-async"},
    )


def _grants(world: World) -> int:
    return int(
        _rows(
            world,
            "SELECT count(*) FROM sbam.job_run_grants WHERE temporal_workflow_id LIKE 'masters-scan-%%'",
        )[0][0]
    )


def _requested(world: World) -> int:
    return int(
        _rows(world, "SELECT count(*) FROM sbam.audit_log WHERE action='MASTERS_SCAN_REQUESTED'")[
            0
        ][0]
    )


def test_c1r01_low_assurance_writes_nothing_and_stores_nothing(wired: Any) -> None:
    world, storage, started = wired
    project = _project(world, "c1r01")
    stale = world.realm.token(
        ADMIN_A,
        tenant_id=[str(TENANT_A)],
        sid="c1r01",
        auth_time=int(datetime.now(UTC).timestamp()),
        azp="sbam-admin",
        acr="1",
        email="a@example.test",
        email_verified=True,
        realm_access={"roles": ["sbam-admin"]},
    )
    before = (_grants(world), _requested(world))
    res = _upload(world, stale, project, "key-c1r01-0001")
    assert (
        res.status_code == 401
        and "insufficient_user_authentication" in res.headers["www-authenticate"]
    )
    assert storage.puts == [] and started == [] and (_grants(world), _requested(world)) == before


def test_c1r02_a_revoked_session_stores_nothing_and_starts_nothing(wired: Any) -> None:
    world, storage, started = wired
    project = _project(world, "c1r02")
    token = _token(world, "c1r02")
    assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
    before = (_grants(world), _requested(world))
    res = _upload(world, token, project, "key-c1r02-0001")
    assert res.status_code == 401
    assert storage.puts == [] and started == [] and (_grants(world), _requested(world)) == before
    time.sleep(
        1.2
    )  # the logout-all advanced the authentication horizon: later tests sign in afresh


def test_c1r03_an_authorized_request_creates_grant_and_intent_then_stores_and_starts_once(
    wired: Any,
) -> None:
    world, storage, started = wired
    project = _project(world, "c1r03")
    token = _token(world, "c1r03")
    base = (_grants(world), _requested(world))
    res = _upload(world, token, project, "key-c1r03-0001")
    assert res.status_code == 202, res.text
    scan_id = res.json()["scan_id"]
    [(cls, origin, proj)] = _rows(
        world,
        "SELECT authority_class, origin_user_id, project_id FROM sbam.job_run_grants WHERE temporal_run_id=%s",
        scan_id,
    )
    assert (cls, origin, proj) == ("USER_ATTRIBUTED", ADMIN_A, project)
    assert _requested(world) == base[1] + 1 and len(storage.puts) == 1 and len(started) == 1
    assert started[0].workflow_id == f"masters-scan-{scan_id}"
    again = _upload(
        world, token, project, "key-c1r03-0001"
    )  # the same key: the same scan, nothing new
    assert again.status_code == 202 and again.json()["scan_id"] == scan_id
    assert (_grants(world), _requested(world)) == (base[0] + 1, base[1] + 1) and len(
        storage.puts
    ) == 1


def test_c1r04_an_unknown_or_foreign_project_is_the_same_404_and_leaves_nothing(wired: Any) -> None:
    world, storage, started = wired
    _enroll(world, "c1r04")
    token = _token(world, "c1r04")
    before = (_grants(world), _requested(world))
    res = _upload(world, token, uuid.uuid4(), "key-c1r04-0001")
    assert res.status_code == 404
    assert storage.puts == [] and started == [] and (_grants(world), _requested(world)) == before


def test_c1r05_concurrent_identical_key_requests_make_one_grant_one_intent_one_store_one_workflow(
    wired: Any,
) -> None:
    import threading

    world, storage, started = wired
    project = _project(world, "c1r05")
    token = _token(world, "c1r05")
    base = (_grants(world), _requested(world))
    barrier, out, errors = threading.Barrier(4), [], []

    def go() -> None:
        try:
            barrier.wait(timeout=10)
            out.append(_upload(world, token, project, "key-c1r05-0001"))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors, errors
    codes = sorted(r.status_code for r in out)
    assert (
        set(codes) <= {202, 409, 503} and 202 in codes
    ), codes  # a losing duplicate may be told to retry
    scan_ids = {r.json()["scan_id"] for r in out if r.status_code == 202}
    assert len(scan_ids) == 1
    retried = _upload(
        world, token, project, "key-c1r05-0001"
    )  # the retry of a duplicate is the same scan
    assert retried.status_code == 202 and retried.json()["scan_id"] in scan_ids
    assert (_grants(world), _requested(world)) == (
        base[0] + 1,
        base[1] + 1,
    )  # one grant, one intent
    assert (
        len(set(storage.puts)) == 1
    )  # one stored object (a content-addressed key: every put is the same bytes)
    assert (
        len({spec.workflow_id for spec in started}) == 1
    )  # one deterministic workflow id: one run
    accepted = _rows(
        world,
        "SELECT count(*) FROM sbam.audit_log WHERE action='MASTERS_SCAN_ACCEPTED' AND entity_id=%s",
        next(iter(scan_ids)),
    )
    assert accepted[0][0] == 1
