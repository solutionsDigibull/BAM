# ruff: noqa: E501
"""Joined-command acceptance for the ingest document writers: delete, restore, retry (+ its compensation).

Real PostgreSQL, restricted COMMAND logins, real central authority (the `world` fixture). Seeds through the
owner connection; every request goes over HTTP through the gated app with the joined runtime mounted.
"""

import threading
import time
import uuid
from typing import Any

from joined_pg_harness import (
    World,
    _gated,
    as_temporal_client,
    assert_command_evidence,
    assert_no_command_evidence,
    enroll,
    fde_token,
    joined,
    key,
    revoke_all,
    scalar,
    seed_fde_project,
    world,
)
from pydantic import SecretStr
from test_db_routing_on_postgres import ADMIN_A, TENANT_A


def _seed_document(w: World, pid: str, state: str = "PARSED") -> tuple[str, str]:
    doc, ver = str(uuid.uuid4()), str(uuid.uuid4())
    with w.root() as root:
        root.execute(
            "INSERT INTO sbam.documents(id,tenant_id,project_id,title,row_version) "
            "VALUES(%s,(SELECT tenant_id FROM sbam.projects WHERE id=%s),%s,'joined.pdf',1)",
            (doc, pid, pid),
        )
        root.execute(
            "INSERT INTO sbam.document_versions(id,tenant_id,project_id,document_id,state,storage_key,sha256,size,mime,row_version) "
            "VALUES(%s,(SELECT tenant_id FROM sbam.projects WHERE id=%s),%s,%s,%s,%s,%s,4,'application/pdf',1)",
            (ver, pid, pid, doc, state, "k-" + ver, "b" * 64),
        )
    return doc, ver


def test_ing01_delete_and_restore_commit_business_audit_and_journal(world: World) -> None:
    fde, pid = seed_fde_project(world, "Ing01")
    doc, ver = _seed_document(world, pid)
    token = fde_token(world, fde, "ing01")
    enroll(world, token)
    with joined(world):
        k1 = key("op-ing01d")
        res = _gated(
            world,
            "DELETE",
            f"/projects/{pid}/documents/{doc}",
            token,
            headers={"Idempotency-Key": k1},
        )
        assert res.status_code == 204, res.text
        assert (
            scalar(world, "SELECT deleted_at IS NOT NULL FROM sbam.documents WHERE id=%s", (doc,))
            is True
        )
        assert (
            scalar(world, "SELECT state FROM sbam.document_versions WHERE id=%s", (ver,))
            == "DELETED"
        )
        assert_command_evidence(world, "document_delete", k1)
        replay = _gated(
            world,
            "DELETE",
            f"/projects/{pid}/documents/{doc}",
            token,
            headers={"Idempotency-Key": k1},
        )
        assert replay.status_code == 409, replay.text
        k2 = key("op-ing01r")
        res = _gated(
            world,
            "POST",
            f"/projects/{pid}/documents/{doc}/restore",
            token,
            headers={"Idempotency-Key": k2},
        )
        assert res.status_code == 200, res.text
        assert (
            scalar(world, "SELECT deleted_at IS NULL FROM sbam.documents WHERE id=%s", (doc,))
            is True
        )
        assert_command_evidence(world, "document_restore", k2)


def test_ing02_unassigned_fde_is_refused_without_change(world: World) -> None:
    fde, pid = seed_fde_project(world, "Ing02", assigned=False)
    doc, _ = _seed_document(world, pid)
    token = fde_token(world, fde, "ing02")
    enroll(world, token, "/projects")
    with joined(world):
        k = key("op-ing02")
        res = _gated(
            world,
            "DELETE",
            f"/projects/{pid}/documents/{doc}",
            token,
            headers={"Idempotency-Key": k},
        )
        assert res.status_code == 404, res.text
    assert (
        scalar(world, "SELECT deleted_at IS NULL FROM sbam.documents WHERE id=%s", (doc,)) is True
    )


def test_ing03_archived_project_refuses_delete(world: World) -> None:
    fde, pid = seed_fde_project(world, "Ing03")
    doc, _ = _seed_document(world, pid)
    with world.root() as root:
        root.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (pid,))
    token = fde_token(world, fde, "ing03")
    enroll(world, token)
    with joined(world):
        res = _gated(
            world,
            "DELETE",
            f"/projects/{pid}/documents/{doc}",
            token,
            headers={"Idempotency-Key": key("op-ing03")},
        )
        assert res.status_code == 409, res.text
    assert (
        scalar(world, "SELECT deleted_at IS NULL FROM sbam.documents WHERE id=%s", (doc,)) is True
    )


def test_ing04_revoked_session_commits_nothing(world: World) -> None:
    fde, pid = seed_fde_project(world, "Ing04")
    doc, _ = _seed_document(world, pid)
    token = fde_token(world, fde, "ing04")
    enroll(world, token)
    revoke_all(world, token)  # the SAME (now revoked) session replays its token
    with joined(world):
        k = key("op-ing04")
        res = _gated(
            world,
            "DELETE",
            f"/projects/{pid}/documents/{doc}",
            token,
            headers={"Idempotency-Key": k},
        )
        assert res.status_code in {401, 404}, res.text
    assert (
        scalar(world, "SELECT deleted_at IS NULL FROM sbam.documents WHERE id=%s", (doc,)) is True
    )
    assert_no_command_evidence(world, "document_delete", k)


def test_ing17_document_download_audit_write_follows_the_link_holders_live_session(
    world: World,
) -> None:
    """#895's consuming side (document_content): the DOCUMENT_DOWNLOADED audit row is a joined
    command now too, same as issuing the link. A copied/replayed link cannot write it once the
    issuing session is revoked, even though the link's own signature is still unexpired."""
    fde, pid = seed_fde_project(world, "Ing17")
    doc, ver = _seed_document(world, pid)
    with world.root() as root:
        root.execute("UPDATE sbam.document_versions SET scan_status='CLEAN' WHERE id=%s", (ver,))
    token = fde_token(world, fde, "ing17")
    enroll(world, token)
    old_key = world.gated_app.state.settings.storage_signing_key
    world.gated_app.state.settings.storage_signing_key = SecretStr("k" * 40)
    try:
        with joined(world):
            access_res = _gated(world, "GET", f"/projects/{pid}/documents/{doc}/access", token)
            assert access_res.status_code == 200, access_res.text
            link = access_res.json()["url"].removeprefix("/api/v1")
            content_res = _gated(world, "GET", link, token)
            assert content_res.status_code != 401, content_res.text  # the live session may write
            assert (
                scalar(
                    world,
                    "SELECT count(*) FROM sbam.audit_log WHERE action='DOCUMENT_DOWNLOADED' AND entity_id=%s",
                    (doc,),
                )
                == 1
            )
            revoke_all(world, token)  # the SAME (now revoked) session replays the SAME link
            replay_res = _gated(world, "GET", link, token)
            assert replay_res.status_code in {401, 404}, replay_res.text
            assert (
                scalar(
                    world,
                    "SELECT count(*) FROM sbam.audit_log WHERE action='DOCUMENT_DOWNLOADED' AND entity_id=%s",
                    (doc,),
                )
                == 1
            )  # unchanged: still exactly the one row the live session wrote
    finally:
        world.gated_app.state.settings.storage_signing_key = old_key


def test_ing18_the_admin_bypass_download_binds_to_admin_role_not_fde(world: World) -> None:
    """document_content's OTHER authorization path (sbam-admin/super-admin, no project assignment
    needed) must bind to SessionRole.ADMIN, not FDE - run_joined hard-checks role.value in
    user.roles, so the wrong one is a 503 (CustomerAdapterUnavailableError), not a silent downgrade.
    No real endpoint currently issues an admin a signed link (document_access's dependency chain
    requires the literal sbam-fde role), so there is no legitimate way to drive this branch through
    the API end to end; the signature is computed directly here, the same way test_895's tampered-
    link cases do, to exercise document_content's admin-bypass branch on its own terms."""
    from sbam_api.ingest import access
    from sbam_api.storage.signing import link_holder

    _, pid = seed_fde_project(world, "Ing18", assigned=False)
    doc, ver = _seed_document(world, pid)
    with world.root() as root:
        root.execute("UPDATE sbam.document_versions SET scan_status='CLEAN' WHERE id=%s", (ver,))
    token = world.realm.token(
        ADMIN_A,
        tenant_id=[str(TENANT_A)],
        sid="ing18",
        auth_time=int(time.time()),
        azp="sbam-admin",
        acr="2",
        email="a@example.test",
        email_verified=True,
        realm_access={"roles": ["sbam-admin"]},
    )
    assert _gated(world, "GET", "/admin/projects", token).status_code == 200  # enrolled
    old_key = world.gated_app.state.settings.storage_signing_key
    secret = "k" * 40
    world.gated_app.state.settings.storage_signing_key = SecretStr(secret)
    try:
        with joined(world):
            exp = int(time.time()) + access.ACCESS_TTL
            holder = link_holder(str(ADMIN_A), "ing18")
            sig = access.sign(secret, TENANT_A, uuid.UUID(pid), uuid.UUID(doc), exp, holder)
            link = f"/document-access/{doc}?t={TENANT_A}&p={pid}&exp={exp}&sig={sig}"
            res = _gated(world, "GET", link, token)
            assert res.status_code != 401, res.text  # the live admin session may write
            assert (
                scalar(
                    world,
                    "SELECT count(*) FROM sbam.audit_log WHERE action='DOCUMENT_DOWNLOADED' AND entity_id=%s",
                    (doc,),
                )
                == 1
            )
            revoke_all(world, token)
            replay = _gated(world, "GET", link, token)
            assert replay.status_code in {401, 404}, replay.text
            assert (
                scalar(
                    world,
                    "SELECT count(*) FROM sbam.audit_log WHERE action='DOCUMENT_DOWNLOADED' AND entity_id=%s",
                    (doc,),
                )
                == 1
            )  # unchanged
    finally:
        world.gated_app.state.settings.storage_signing_key = old_key


def test_ing05_retry_without_temporal_compensates_through_its_own_command(world: World) -> None:
    fde, pid = seed_fde_project(world, "Ing05")
    doc, ver = _seed_document(world, pid, "SCAN_FAILED")
    token = fde_token(world, fde, "ing05")
    enroll(world, token)
    with joined(world):
        k = key("op-ing05")
        res = _gated(
            world,
            "POST",
            f"/projects/{pid}/documents/{doc}/retry",
            token,
            headers={"Idempotency-Key": k},
        )
        assert res.status_code == 503, res.text  # no Temporal in this fixture: the start fails
    assert_command_evidence(world, "document_retry", k)
    # the compensation ran as its own joined command: the version is retryable again
    assert (
        scalar(world, "SELECT state FROM sbam.document_versions WHERE id=%s", (ver,))
        == "SCAN_FAILED"
    )
    assert (
        scalar(
            world, "SELECT count(*) FROM sbam.audit_log WHERE action='DOCUMENT_RETRY_UNDO_COMMAND'"
        )
        >= 1
    )


def _upload_body(*names: str) -> dict[str, object]:
    return {"files": [{"name": n, "size": 10, "mime": "application/pdf"} for n in names]}


def _reservations(w: World, pid: str) -> int:
    return int(
        scalar(w, "SELECT count(*) FROM sbam.upload_reservations WHERE project_id=%s", (pid,))
    )


def test_ing06_upload_request_commits_reservations_audit_and_journal_once(world: World) -> None:
    fde, pid = seed_fde_project(world, "Ing06")
    token = fde_token(world, fde, "ing06")
    enroll(world, token)
    world.gated_app.state.settings.upload_token_key = SecretStr("u" * 40)
    with joined(world):
        k = key("op-ing06")
        res = _gated(
            world,
            "POST",
            f"/projects/{pid}/uploads",
            token,
            json=_upload_body("a.pdf", "b.pdf"),
            headers={"Idempotency-Key": k},
        )
        assert res.status_code == 201, res.text
        assert len(res.json()["accepted"]) == 2
        assert _reservations(world, pid) == 2
        assert (
            scalar(
                world,
                "SELECT count(*) FROM sbam.audit_log WHERE action='UPLOAD_ACCEPTED' AND correlation_id=%s",
                (k,),
            )
            == 2
        )
        assert_command_evidence(world, "upload_request", k)
        replay = _gated(
            world,
            "POST",
            f"/projects/{pid}/uploads",
            token,
            json=_upload_body("a.pdf", "b.pdf"),
            headers={"Idempotency-Key": k},
        )
        assert replay.status_code == 409, replay.text
    assert _reservations(world, pid) == 2  # the replay wrote nothing


def test_ing07_upload_request_refusals_write_no_reservation(world: World) -> None:
    world.gated_app.state.settings.upload_token_key = SecretStr("u" * 40)
    # unassigned FDE -> 404, 0 rows ; cross-tenant is the same 404 (the project is not visible)
    fde, pid = seed_fde_project(world, "Ing07a", assigned=False)
    token = fde_token(world, fde, "ing07a")
    enroll(world, token, "/projects")
    with joined(world):
        k = key("op-ing07a")
        res = _gated(
            world,
            "POST",
            f"/projects/{pid}/uploads",
            token,
            json=_upload_body("a.pdf"),
            headers={"Idempotency-Key": k},
        )
        assert res.status_code == 404, res.text
    assert _reservations(world, pid) == 0
    assert_no_command_evidence(world, "upload_request", k)
    # revoked session -> 0 rows
    fde, pid = seed_fde_project(world, "Ing07b")
    token = fde_token(world, fde, "ing07b")
    enroll(world, token)
    revoke_all(world, token)
    with joined(world):
        k = key("op-ing07b")
        res = _gated(
            world,
            "POST",
            f"/projects/{pid}/uploads",
            token,
            json=_upload_body("a.pdf"),
            headers={"Idempotency-Key": k},
        )
        assert res.status_code in {401, 404}, res.text
    assert _reservations(world, pid) == 0
    assert_no_command_evidence(world, "upload_request", k)
    # an all-rejected request commits ONLY the rejection audit (+ the command audit), never a reservation
    fde, pid = seed_fde_project(world, "Ing07c")
    token = fde_token(world, fde, "ing07c")
    enroll(world, token)
    with joined(world):
        k = key("op-ing07c")
        res = _gated(
            world,
            "POST",
            f"/projects/{pid}/uploads",
            token,
            json=_upload_body("evil.exe"),
            headers={"Idempotency-Key": k},
        )
        assert res.status_code == 415, res.text
    assert _reservations(world, pid) == 0
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='UPLOAD_REJECTED' AND correlation_id=%s",
            (k,),
        )
        == 1
    )


def test_ing08_parallel_upload_requests_never_exceed_the_slot_limit(world: World) -> None:
    from sbam_contracts.documents import MAX_ACTIVE_FILES

    world.gated_app.state.settings.upload_token_key = SecretStr("u" * 40)
    fde, pid = seed_fde_project(world, "Ing08")
    token = fde_token(world, fde, "ing08")
    enroll(world, token)
    names = [
        f"f{i}.pdf" for i in range(MAX_ACTIVE_FILES - 1)
    ]  # each request alone leaves one slot only
    statuses: list[int] = []
    with joined(world):

        def one(n: int) -> None:
            r = _gated(
                world,
                "POST",
                f"/projects/{pid}/uploads",
                token,
                json=_upload_body(*names[: MAX_ACTIVE_FILES - 1]),
                headers={"Idempotency-Key": key(f"op-ing08{n}")},
            )
            statuses.append(r.status_code)

        threads = [threading.Thread(target=one, args=(n,)) for n in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(90)
    assert statuses == [201, 201], statuses  # the loser is partially accepted, never refused
    # advisory slot lock: check+add is one step, so exactly the limit is reserved (19 + the 1 slot left), never 2*19
    assert _reservations(world, pid) == MAX_ACTIVE_FILES


def test_ing09_parallel_delete_of_one_document_deletes_once(world: World) -> None:
    fde, pid = seed_fde_project(world, "Ing09")
    doc, _ = _seed_document(world, pid)
    token = fde_token(world, fde, "ing09")
    enroll(world, token)
    codes: list[int] = []
    with joined(world):

        def one(n: int) -> None:
            r = _gated(
                world,
                "DELETE",
                f"/projects/{pid}/documents/{doc}",
                token,
                headers={"Idempotency-Key": key(f"op-ing09{n}")},
            )
            codes.append(r.status_code)

        threads = [threading.Thread(target=one, args=(n,)) for n in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(90)
    assert sorted(codes) == [
        204,
        404,
    ], codes  # the second sees the committed delete (row lock), no deadlock
    # the business effect happens once: one DOCUMENT_DELETED audit (the 404 loser only journals its refusal)
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='DOCUMENT_DELETED' AND entity_id=%s",
            (doc,),
        )
        == 1
    )


# --- tusd webhooks: restricted identity (signed capability + committed reservation, RLS on the derived tenant)

HOOK_URL = "http://testserver:8001/api/v1/internal/tusd/hooks"
HOOK_SECRET = "h" * 40
UPLOAD_KEY = "u" * 40
PDF = b"%PDF-1.4 webhook"


def _hooks_world(w: World) -> None:
    s = w.gated_app.state.settings
    s.upload_token_key = SecretStr(UPLOAD_KEY)
    s.tusd_hook_secret = SecretStr(HOOK_SECRET)


def _hook(w: World, kind: str, upload: dict[str, object], secret: str | None = HOOK_SECRET) -> Any:
    headers = {"x-tusd-hook-secret": secret} if secret is not None else {}
    return w.gated.post(HOOK_URL, json={"Type": kind, "Event": {"Upload": upload}}, headers=headers)


def _announce(w: World, pid: str, token: str, name: str = "w.pdf") -> str:
    with joined(w):
        res = _gated(
            w, "POST", f"/projects/{pid}/uploads", token,
            json={"files": [{"name": name, "size": len(PDF), "mime": "application/pdf"}]},
            headers={"Idempotency-Key": key("op-wh")},
        )  # fmt: skip
    assert res.status_code == 201, res.text
    return str(res.json()["token"])


def _pre(w: World, pid: str, upload_token: str, name: str = "w.pdf", size: int = len(PDF)) -> Any:
    return _hook(
        w, "pre-create",
        {"Size": size, "SizeIsDeferred": False, "MetaData": {"token": upload_token, "filename": name, "project_id": pid}},
    )  # fmt: skip


def _stage(w: World, slot: str, data: bytes = PDF) -> None:
    from pathlib import Path

    from sbam_api.ingest.rules import STAGING

    d = Path(w.gated_app.state.settings.storage_root) / STAGING
    d.mkdir(parents=True, exist_ok=True)
    (d / slot).write_bytes(data)


def _versions(w: World, pid: str) -> int:
    return int(scalar(w, "SELECT count(*) FROM sbam.document_versions WHERE project_id=%s", (pid,)))


def _finish(w: World, slot: str, meta: dict[str, str], size: int = len(PDF)) -> Any:
    return _hook(w, "post-finish", {"ID": slot, "Size": size, "Offset": size, "MetaData": meta})


def test_ing10_webhooks_register_one_version_on_the_derived_tenant_login(world: World) -> None:
    _hooks_world(world)
    fde, pid = seed_fde_project(world, "Ing10")
    token = fde_token(world, fde, "ing10")
    enroll(world, token)
    up = _announce(world, pid, token)
    res = _pre(world, pid, up)
    assert res.status_code == 200, res.text
    change = res.json()["ChangeFileInfo"]
    slot, meta = change["ID"], change["MetaData"]
    assert set(meta) == {"filename", "project_id", "tenant_id", "proof"}
    assert (
        scalar(world, "SELECT status FROM sbam.upload_reservations WHERE id=%s", (slot,))
        == "CREATED"
    )
    _stage(world, slot)
    assert _finish(world, slot, meta).status_code == 200
    assert _versions(world, pid) == 1
    assert (
        scalar(world, "SELECT status FROM sbam.upload_reservations WHERE id=%s", (slot,))
        == "FINISHED"
    )
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='DOCUMENT_UPLOADED' AND entity_id=%s",
            (slot,),
        )
        == 1
    )
    # a retried post-finish: still exactly one version, one audit
    assert _finish(world, slot, meta).status_code == 200
    assert _versions(world, pid) == 1
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='DOCUMENT_UPLOADED' AND entity_id=%s",
            (slot,),
        )
        == 1
    )


def test_ing11_forged_expired_or_foreign_capabilities_touch_nothing(world: World) -> None:
    import uuid as _uuid

    from sbam_api.db.base import utcnow
    from sbam_api.ingest import tokens
    from test_auth import TENANT_B
    from test_db_routing_on_postgres import TENANT_A

    _hooks_world(world)
    fde, pid = seed_fde_project(world, "Ing11")
    token = fde_token(world, fde, "ing11")
    enroll(world, token)
    up = _announce(world, pid, token)
    # forged token: refused, no reservation moves
    forged = up[:-4] + ("AAAA" if not up.endswith("AAAA") else "BBBB")
    res = _pre(world, pid, forged)
    assert res.status_code == 200 and res.json().get("RejectUpload") is True
    # token of another project (T08) is refused with its audit
    other_pid = str(_uuid.uuid4())
    res = _pre(world, other_pid, up)
    assert res.json().get("RejectUpload") is True
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.upload_reservations WHERE project_id=%s AND status='CREATED'",
            (pid,),
        )
        == 0
    )
    # a genuine pre-create, then forged finishes
    res = _pre(world, pid, up)
    change = res.json()["ChangeFileInfo"]
    slot, meta = change["ID"], change["MetaData"]
    _stage(world, slot)
    assert _finish(world, slot, {**meta, "proof": "AAAA"}).status_code == 200
    assert (
        _finish(world, slot, {**meta, "tenant_id": str(TENANT_B)}).status_code == 200
    )  # proof binds tenant A
    # a VALID proof bound to tenant B for tenant A's slot: genuine HMAC, but B's login cannot see A's rows (RLS)
    b_meta = {
        **meta,
        "tenant_id": str(TENANT_B),
        "proof": tokens.proof(UPLOAD_KEY, _uuid.UUID(slot), _uuid.UUID(pid), TENANT_B),
    }
    assert _finish(world, slot, b_meta).status_code == 200
    assert _versions(world, pid) == 0
    assert (
        scalar(world, "SELECT status FROM sbam.upload_reservations WHERE id=%s", (slot,))
        == "CREATED"
    )
    # wrong hook secret never reaches the database
    assert (
        _hook(
            world,
            "post-finish",
            {"ID": slot, "Size": 1, "Offset": 1, "MetaData": meta},
            secret="nope",  # noqa: S106 - deliberately wrong hook secret
        ).status_code
        == 401
    )
    # the genuine finish still works afterwards (nothing above consumed the slot)
    assert _finish(world, slot, meta).status_code == 200
    assert _versions(world, pid) == 1
    assert TENANT_A  # tenant under test


def test_ing12_parallel_post_finish_registers_once(world: World) -> None:
    """Three racing finishes of one slot, each on the derived tenant's restricted login: the slot
    row lock serializes them, so one registers and the rest see FINISHED (no second version).
    Drives the registration step the hook route runs (the route's TestClient cannot be shared by
    threads: its event loop is per call)."""
    import importlib
    from pathlib import Path
    from uuid import UUID

    from sbam_api.db.session import app_sessions

    ingest_router = importlib.import_module("sbam_api.ingest.router")
    from sbam_api.ingest import service
    from sbam_api.ingest.rules import STAGING
    from sbam_api.storage.factory import make_backend

    _hooks_world(world)
    fde, pid = seed_fde_project(world, "Ing12")
    token = fde_token(world, fde, "ing12")
    enroll(world, token)
    up = _announce(world, pid, token)
    change = _pre(world, pid, up).json()["ChangeFileInfo"]
    slot, meta = change["ID"], change["MetaData"]
    _stage(world, slot)
    settings = world.gated_app.state.settings
    sessions = app_sessions(world.gated_app.state)
    storage = make_backend(settings)
    tenant = service.finish_tenant(UPLOAD_KEY, slot, meta)
    assert tenant is not None
    results: list[object] = []

    def one() -> None:
        with ingest_router._webhook_session(sessions, tenant) as session:
            results.append(
                service.post_finish(
                    session, storage, UPLOAD_KEY, Path(settings.storage_root) / STAGING,
                    slot, meta, len(PDF), len(PDF),
                )
            )  # fmt: skip

    threads = [threading.Thread(target=one) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(90)
    assert len(results) == 3 and all(r is not None for r in results), results
    assert len({getattr(r, "version_id", None) for r in results}) == 1
    assert _versions(world, pid) == 1
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='DOCUMENT_UPLOADED' AND entity_id=%s",
            (slot,),
        )
        == 1
    )
    assert UUID(slot)


def test_ing13_a_legacy_tenantless_proof_cannot_finish_on_a_routed_session(world: World) -> None:
    """Fail closed: an upload that predates the tenant-bound proof finishes only on non-routed sessions."""
    import uuid as _uuid

    from sbam_api.ingest import tokens

    _hooks_world(world)
    fde, pid = seed_fde_project(world, "Ing13")
    token = fde_token(world, fde, "ing13")
    enroll(world, token)
    up = _announce(world, pid, token)
    change = _pre(world, pid, up).json()["ChangeFileInfo"]
    slot = change["ID"]
    _stage(world, slot)
    legacy = {
        "filename": "w.pdf",
        "project_id": pid,
        "proof": tokens.proof(
            UPLOAD_KEY, _uuid.UUID(slot), _uuid.UUID(pid)
        ),  # genuine v1 HMAC, no tenant
    }
    assert (
        _finish(world, slot, legacy).status_code == 200
    )  # tusd is always answered, nothing registers
    assert _versions(world, pid) == 0
    assert (
        scalar(world, "SELECT status FROM sbam.upload_reservations WHERE id=%s", (slot,))
        == "CREATED"
    )
    assert (
        _finish(world, slot, change["MetaData"]).status_code == 200
    )  # the tenant-bound proof still works
    assert _versions(world, pid) == 1


def test_ing14_post_finish_starts_ingestion_through_the_derived_tenant_job_login(
    world: World,
) -> None:
    """The route tail after registration (start the version's ingestion, mirror the run, mark it started)
    must run on the derived tenant's JOB login too, never on a tenantless request session."""
    from test_pipeline_start_joined_postgres import FakeTemporal

    _hooks_world(world)
    fake = FakeTemporal()
    world.gated_app.state.temporal = fake
    fde, pid = seed_fde_project(world, "Ing14")
    token = fde_token(world, fde, "ing14")
    enroll(world, token)
    up = _announce(world, pid, token)
    change = _pre(world, pid, up).json()["ChangeFileInfo"]
    slot, meta = change["ID"], change["MetaData"]
    _stage(world, slot)
    try:
        res = _finish(world, slot, meta)
        assert res.status_code == 200, res.text
        assert _versions(world, pid) == 1
        assert len(fake.started) == 1  # the ingestion workflow was started for the new version
        assert (
            scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE project_id=%s", (pid,))
            == 1
        )
        assert (
            scalar(
                world,
                "SELECT ingestion_started_at IS NOT NULL FROM sbam.document_versions WHERE id=%s",
                (slot,),
            )
            is True
        )
    finally:
        world.gated_app.state.temporal = None


def test_ing15_the_stale_waiting_sweep_visits_each_tenant_on_its_own_job_login(
    world: World,
) -> None:
    """Routed, there is no cross-tenant identity: the sweep iterates the bound tenants, so a stale UPLOADED
    version is started and marked on ITS tenant's JOB login, and a failing start is deferred (touched).
    """
    import asyncio
    from datetime import UTC, datetime, timedelta

    from sbam_api.db.session import app_sessions
    from sbam_api.ingest.ingestion import start_stale_waiting
    from test_pipeline_start_joined_postgres import FakeTemporal

    _fde, pid = seed_fde_project(world, "Ing15")
    _doc, ver = _seed_document(world, pid, "UPLOADED")
    with world.root() as root:
        root.execute(
            "UPDATE sbam.document_versions SET updated_at=now()-interval '2 hours' WHERE id=%s",
            (ver,),
        )
    fake = FakeTemporal()
    sessions = app_sessions(world.gated_app.state)
    started, failed = asyncio.run(
        start_stale_waiting(fake, sessions, datetime.now(UTC) - timedelta(minutes=30))  # type: ignore[arg-type]
    )
    assert (started, failed) >= (1, 0) and len(fake.started) >= 1
    assert (
        scalar(
            world,
            "SELECT ingestion_started_at IS NOT NULL FROM sbam.document_versions WHERE id=%s",
            (ver,),
        )
        is True
    )
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE project_id=%s", (pid,)) == 1
    # a rejected start is deferred, never started twice
    _doc2, ver2 = _seed_document(world, pid, "UPLOADED")
    with world.root() as root:
        root.execute(
            "UPDATE sbam.document_versions SET updated_at=now()-interval '2 hours' WHERE id=%s",
            (ver2,),
        )
    rejecting = FakeTemporal(reject=True)
    _, failed2 = asyncio.run(
        start_stale_waiting(
            as_temporal_client(rejecting), sessions, datetime.now(UTC) - timedelta(minutes=30)
        )
    )
    assert failed2 >= 1
    assert (
        scalar(
            world,
            "SELECT ingestion_started_at IS NULL AND updated_at > now()-interval '10 minutes' FROM sbam.document_versions WHERE id=%s",
            (ver2,),
        )
        is True
    )


def test_ing16_the_ingest_start_is_backed_by_one_idempotent_recovery_fenced_system_grant(
    world: World,
) -> None:
    """A retry of the same logical start reuses the grant (never a fresh one for an unknown outcome); a stale recovery
    generation, an archived project or no fence starts NOTHING; revoked work is never revived as system authority.
    """
    import asyncio
    from datetime import timedelta

    from sbam_api.core import job_command
    from sbam_api.db.repository import TenantContext
    from sbam_api.db.session import app_sessions
    from sbam_api.identity.joined_runtime import IsolatedRecoveryFence
    from sbam_api.ingest.ingestion import start_ingestion_run
    from test_db_routing_on_postgres import TENANT_A
    from test_pipeline_start_joined_postgres import FakeTemporal

    _fde, pid = seed_fde_project(world, "Ing16")
    _doc, ver = _seed_document(world, pid, "UPLOADED")
    sessions = app_sessions(world.gated_app.state)
    ctx = TenantContext(TENANT_A, uuid.UUID(pid))

    from sbam_api.db.routing import worker_tenant_scope

    def start(client: object, version: str = ver) -> object:
        with worker_tenant_scope(TENANT_A):  # as the hook tail / sweep run it
            return asyncio.run(start_ingestion_run(client, sessions, ctx, uuid.UUID(version), "c"))  # type: ignore[arg-type]

    down = FakeTemporal(reject=True)
    assert (
        start(down) is None and start(down) is None
    )  # unknown outcome twice: ONE grant, same logical intent
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.job_run_grants WHERE project_id=%s AND temporal_workflow_id=%s",
            (pid, f"ingest-{ver}"),
        )
        == 1
    )
    up = FakeTemporal()
    assert (
        start(up) is not None and len(up.started) == 1
    )  # the same grant backs the successful start
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.job_run_grants WHERE project_id=%s AND temporal_workflow_id=%s",
            (pid, f"ingest-{ver}"),
        )
        == 1
    )
    # a genuine new execution (the first run is now recorded) is a NEW logical start => a new grant
    assert start(FakeTemporal()) is not None
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.job_run_grants WHERE project_id=%s AND temporal_workflow_id=%s",
            (pid, f"ingest-{ver}"),
        )
        == 2
    )
    # refusals start nothing
    _doc2, ver2 = _seed_document(world, pid, "UPLOADED")
    t = FakeTemporal()
    job_command.set_recovery_fence(None)  # no fence: fail closed
    assert start(t, ver2) is None and t.started == {}
    job_command.set_recovery_fence(IsolatedRecoveryFence(lifetime=timedelta(seconds=25)))
    with world.root() as root:
        root.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (pid,))
    assert start(t, ver2) is None and t.started == {}
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.job_run_grants WHERE temporal_workflow_id=%s",
            (f"ingest-{ver2}",),
        )
        == 0
    )
    with world.root() as root:
        root.execute("UPDATE sbam.projects SET status='ACTIVE' WHERE id=%s", (pid,))
