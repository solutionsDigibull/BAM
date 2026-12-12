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


def _token_b(world: World, sid: str) -> str:
    from test_db_routing_on_postgres import ADMIN_B, TENANT_B

    return world.realm.token(
        ADMIN_B,
        tenant_id=[str(TENANT_B)],
        sid=sid,
        auth_time=int(datetime.now(UTC).timestamp()),
        azp="sbam-admin",
        acr="2",
        email="b@example.test",
        email_verified=True,
        realm_access={"roles": ["sbam-admin"]},
    )


def _problem(res: Any) -> dict[str, Any]:
    return {k: v for k, v in res.json().items() if k != "correlation_id"}


def test_sw06_another_tenant_cannot_read_a_scan_its_bytes_or_its_artifacts(rig: Any) -> None:
    """Cross-tenant by scan id, storage key and signed link: the same refusal as an unknown id, nothing readable, and
    the scan's artifacts are exactly as they were."""
    from sbam_api.core.conventions import ApiError
    from sbam_api.db.repository import TenantContext
    from sbam_api.storage import signing
    from test_db_routing_on_postgres import ADMIN_B, TENANT_B

    world, state, started, _clamd = rig
    up, _ = _request(world, "sw06", workbook(), "key-sw06-0001")
    scan_id = up.json()["scan_id"]
    inp = started[-1].input
    key = inp.pending_key
    before = (
        _ops(world, scan_id),
        _rows(world, "SELECT count(*) FROM sbam.audit_log WHERE entity_id=%s", str(scan_id)),
    )
    stored = state.storage.get(key)
    other = _token_b(world, "sw06b")
    assert (
        _gated(world, "GET", "/admin/projects", other).status_code == 200
    )  # tenant B's session is enrolled
    # 1. by scan id: the very answer for an id that never existed
    unknown = _gated(world, "GET", f"/admin/masters/scans/{uuid.uuid4()}", other)
    foreign = _gated(world, "GET", f"/admin/masters/scans/{scan_id}", other)
    assert foreign.status_code == unknown.status_code == 404 and _problem(foreign) == _problem(
        unknown
    )
    # 2. by storage key: a link tenant B's holder signs for tenant A's key is refused, and no link is ever issued to B
    from pydantic import SecretStr

    secret = "sw06-signing-key-" + "k" * 32
    state.settings = state.settings.model_copy(update={"storage_signing_key": SecretStr(secret)})
    holder = signing.link_holder(ADMIN_B, "sw06b")
    exp = int(time.time()) + 300
    forged = (
        f"/files/{key}?exp={exp}&sig={signing._signature(secret, key, exp, None, None, holder)}"
    )
    res = _gated(world, "GET", forged, other)
    assert res.status_code in (403, 404) and stored not in res.content
    with pytest.raises(ApiError) as issued:
        signing.signed_url(secret, key, TenantContext(TENANT_B), 300, holder=holder)
    assert issued.value.status == 404
    # 3. by tenant A's own link presented by tenant B: another holder fails the signature
    own = signing.signed_url(
        secret, key, TenantContext(TENANT_A), 300, holder=signing.link_holder(ADMIN_A, "sw06")
    )
    copied = _gated(world, "GET", own.removeprefix("/api/v1"), other)
    assert copied.status_code in (403, 404) and stored not in copied.content
    # the scan's artifacts are untouched, and the owner can still read the status
    assert state.storage.get(key) == stored
    after = (
        _ops(world, scan_id),
        _rows(world, "SELECT count(*) FROM sbam.audit_log WHERE entity_id=%s", str(scan_id)),
    )
    assert after == before
    mine = _gated(world, "GET", f"/admin/masters/scans/{scan_id}", _token(world, "sw06"))
    assert mine.status_code == 200


def test_sw07_the_evidence_rows_carry_ids_and_counts_never_file_bytes_names_or_content(
    rig: Any,
) -> None:
    world, state, started, clamd = rig
    secret_name = "payroll-secret-name.xlsx"  # noqa: S105 - a file name, not a credential
    _request(world, "sw07a", workbook(), "key-sw07a-0001")
    _work(world, state, clamd, started[-1].input)
    _request(world, "sw07b", eicar_bytes(), "key-sw07b-0001")
    _work(world, state, clamd, started[-1].input)
    allowed = {
        "MASTERS_SCAN_ACCEPTED": None,  # checked below: everything but the raw file name
        "MASTERS_SCAN_REQUESTED": {"kind", "sha256", "project_id", "mode"},
        "MASTERS_SCAN_VERDICT": {"clean", "status", "code", "title", "detail", "errors"},
        "MASTERS_IMPORT_REJECTED": {"sha256", "signature", "reason", "quarantine_key"},
        "JOB_ACTIVITY_COMMITTED": {"activity"},
    }
    rows = _rows(
        world,
        "SELECT action, after::text, after FROM sbam.audit_log WHERE action = ANY(%s)",
        list(allowed),
    )
    assert {r[0] for r in rows} == set(allowed)
    for action, text, payload in rows:
        if allowed[action] is None:
            assert "filename" not in payload and payload["extension"] in {".xlsx", ".pdf", ".yaml"}
            assert "masters.xlsx" not in text
            continue
        assert set(payload) <= allowed[action], (action, set(payload) - allowed[action])
        assert "masters.xlsx" not in text and secret_name not in text
        assert eicar_bytes().decode("latin-1") not in text and "PK\x03\x04" not in text
    verdicts = [p for a, _, p in rows if a == "MASTERS_SCAN_VERDICT"]
    assert {"clean": True} in verdicts and any(v.get("code") == "MALWARE" for v in verdicts)


def _request_doc(world: World, sid: str, name: str, data: bytes, key: str) -> tuple[Any, uuid.UUID]:
    _enroll(world, sid)
    token = _token(world, sid)
    res = _gated(
        world, "POST", "/admin/projects", token, json={"name": "D " + uuid.uuid4().hex[:6]}
    )
    assert res.status_code == 201, res.text
    project = uuid.UUID(res.json()["id"])
    up = _gated(
        world,
        "POST",
        "/admin/master-documents",
        token,
        files={"file": (name, data, "application/octet-stream")},
        data={"project_id": str(project)},
        headers={"idempotency-key": key, "prefer": "respond-async"},
    )
    assert up.status_code == 202, up.text
    return up, project


def _documents(world: World) -> int:
    return int(_rows(world, "SELECT count(*) FROM sbam.master_documents")[0][0])


def test_sw08_a_clean_document_attach_runs_authorize_then_one_fenced_attach(rig: Any) -> None:
    world, state, started, clamd = rig
    up, _ = _request_doc(world, "sw08", "rfq.pdf", b"%PDF-1.7 a clean file", "key-sw08-0001")
    base = _documents(world)
    result = _work(world, state, clamd, started[-1].input)
    scan_id = up.json()["scan_id"]
    assert result.state.value == "DONE", result
    assert _ops(world, scan_id) == ["authorize", "attach"] and clamd.scans == 1
    assert _documents(world) == base + 1 and _count(world, "MASTERS_SCAN_DONE", scan_id) == 1
    again = _work(world, state, clamd, started[-1].input)  # an activity retry after the outcome
    assert again.state.value == "DONE" and clamd.scans == 1 and _documents(world) == base + 1


def test_sw09_an_infected_document_commits_quarantine_evidence_and_creates_no_document(
    rig: Any,
) -> None:
    world, state, started, clamd = rig
    up, _ = _request_doc(world, "sw09", "policy.yaml", eicar_bytes(), "key-sw09-0001")
    base = _documents(world)
    result = _work(world, state, clamd, started[-1].input)
    scan_id = up.json()["scan_id"]
    assert result.state.value == "FAILED" and result.code.value == "MALWARE"
    assert _documents(world) == base and _count(world, "MASTERS_SCAN_VERDICT", scan_id) == 1
    assert (
        _rows(
            world, "SELECT count(*) FROM sbam.audit_log WHERE action='MASTER_DOCUMENT_QUARANTINED'"
        )[0][0]
        >= 1
    )
    assert _ops(world, scan_id) == ["authorize", "attach"]
    scans_before = clamd.scans
    again = _work(world, state, clamd, started[-1].input)
    assert again.state.value == "FAILED" and clamd.scans == scans_before


def test_sw10_a_revoked_admin_cannot_get_a_document_scanned(rig: Any) -> None:
    world, state, started, clamd = rig
    up, _ = _request_doc(world, "sw10", "rfq.pdf", b"%PDF-1.7 b other file", "key-sw10-0001")
    scan_id = up.json()["scan_id"]
    base = _documents(world)
    with world.root() as root:
        root.execute("UPDATE sbam.users SET portal_roles=ARRAY['sbam-fde'] WHERE id=%s", (ADMIN_A,))
    try:
        result = _work(world, state, clamd, started[-1].input)
    finally:
        with world.root() as root:
            root.execute(
                "UPDATE sbam.users SET portal_roles=ARRAY['sbam-admin'] WHERE id=%s", (ADMIN_A,)
            )
    assert result.state.value == "FAILED" and result.code.value == "FORBIDDEN"
    assert clamd.scans == 0 and _ops(world, scan_id) == [] and _documents(world) == base


def _request_tenant_wide(
    world: World,
    sid: str,
    data: bytes,
    key: str,
    path: str = "/admin/masters/import",
    name: str = "masters.xlsx",
) -> Any:
    """The default admin flow: no project. Needs the tenant-scope grant (migration 0110)."""
    _enroll(world, sid)
    token = _token(world, sid)
    form = {"mode": "upsert"} if path.endswith("import") else {}
    up = _gated(
        world,
        "POST",
        path,
        token,
        files={"file": (name, data, "application/octet-stream")},
        data=form,
        headers={"idempotency-key": key, "prefer": "respond-async"},
    )
    assert up.status_code == 202, up.text
    return up


def test_tw01_a_tenant_wide_import_runs_under_a_tenant_scope_grant(rig: Any) -> None:
    world, state, started, clamd = rig
    up = _request_tenant_wide(world, "tw01", workbook(), "key-tw01-0001")
    scan_id = up.json()["scan_id"]
    [(cls, project, origin)] = _rows(
        world,
        "SELECT authority_class, project_id, origin_user_id FROM sbam.job_run_grants WHERE temporal_run_id=%s",
        scan_id,
    )
    assert (cls, project, origin) == ("USER_ATTRIBUTED", None, ADMIN_A)
    result = _work(world, state, clamd, started[-1].input)
    assert result.state.value == "DONE", result
    assert _ops(world, scan_id) == ["authorize", "scan", "write"] and clamd.scans == 1
    assert _count(world, "MASTERS_SCAN_DONE", scan_id) == 1


def test_tw02_a_demoted_admin_cannot_get_a_tenant_wide_upload_scanned(rig: Any) -> None:
    world, state, started, clamd = rig
    up = _request_tenant_wide(world, "tw02", workbook(), "key-tw02-0001")
    scan_id = up.json()["scan_id"]
    with world.root() as root:  # a project membership is NEVER enough for tenant-wide authority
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
        clamd.scans == 0
        and _ops(world, scan_id) == []
        and _count(world, "MASTERS_SCAN_DONE", scan_id) == 0
    )


def test_tw03_a_tenant_wide_attach_and_an_infected_upload_behave_like_the_project_scoped_ones(
    rig: Any,
) -> None:
    world, state, started, clamd = rig
    ok = _request_tenant_wide(
        world,
        "tw03a",
        b"%PDF-1.7 tenant wide",
        "key-tw03a-0001",
        "/admin/master-documents",
        "rfq.pdf",
    )
    base = _documents(world)
    done = _work(world, state, clamd, started[-1].input)
    assert done.state.value == "DONE" and _documents(world) == base + 1
    assert _ops(world, ok.json()["scan_id"]) == ["authorize", "attach"]
    bad = _request_tenant_wide(
        world, "tw03b", eicar_bytes(), "key-tw03b-0001", "/admin/masters/import"
    )
    failed = _work(world, state, clamd, started[-1].input)
    assert failed.state.value == "FAILED" and failed.code.value == "MALWARE"
    assert _ops(world, bad.json()["scan_id"]) == ["authorize", "scan"]
