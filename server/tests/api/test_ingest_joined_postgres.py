# ruff: noqa: F811, E501
"""Joined-command acceptance for the ingest document writers: delete, restore, retry (+ its compensation).

Real PostgreSQL, restricted COMMAND logins, real central authority (the `world` fixture). Seeds through the
owner connection; every request goes over HTTP through the gated app with the joined runtime mounted."""

import threading
import uuid

from joined_pg_harness import (
    World,
    _gated,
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
    return scalar(w, "SELECT count(*) FROM sbam.upload_reservations WHERE project_id=%s", (pid,))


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
    assert sorted(codes) == [204, 404], (
        codes
    )  # the second sees the committed delete (row lock), no deadlock
    # the business effect happens once: one DOCUMENT_DELETED audit (the 404 loser only journals its refusal)
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='DOCUMENT_DELETED' AND entity_id=%s",
            (doc,),
        )
        == 1
    )
