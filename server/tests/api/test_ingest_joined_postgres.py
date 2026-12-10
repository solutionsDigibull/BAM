# ruff: noqa: F811, E501
"""Joined-command acceptance for the ingest document writers: delete, restore, retry (+ its compensation).

Real PostgreSQL, restricted COMMAND logins, real central authority (the `world` fixture). Seeds through the
owner connection; every request goes over HTTP through the gated app with the joined runtime mounted."""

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
        res = _gated(world, "DELETE", f"/projects/{pid}/documents/{doc}", token, headers={"Idempotency-Key": k1})
        assert res.status_code == 204, res.text
        assert scalar(world, "SELECT deleted_at IS NOT NULL FROM sbam.documents WHERE id=%s", (doc,)) is True
        assert scalar(world, "SELECT state FROM sbam.document_versions WHERE id=%s", (ver,)) == "DELETED"
        assert_command_evidence(world, "document_delete", k1)
        replay = _gated(world, "DELETE", f"/projects/{pid}/documents/{doc}", token, headers={"Idempotency-Key": k1})
        assert replay.status_code == 409, replay.text
        k2 = key("op-ing01r")
        res = _gated(world, "POST", f"/projects/{pid}/documents/{doc}/restore", token, headers={"Idempotency-Key": k2})
        assert res.status_code == 200, res.text
        assert scalar(world, "SELECT deleted_at IS NULL FROM sbam.documents WHERE id=%s", (doc,)) is True
        assert_command_evidence(world, "document_restore", k2)


def test_ing02_unassigned_fde_is_refused_without_change(world: World) -> None:
    fde, pid = seed_fde_project(world, "Ing02", assigned=False)
    doc, _ = _seed_document(world, pid)
    token = fde_token(world, fde, "ing02")
    enroll(world, token, "/projects")
    with joined(world):
        k = key("op-ing02")
        res = _gated(world, "DELETE", f"/projects/{pid}/documents/{doc}", token, headers={"Idempotency-Key": k})
        assert res.status_code == 404, res.text
    assert scalar(world, "SELECT deleted_at IS NULL FROM sbam.documents WHERE id=%s", (doc,)) is True


def test_ing03_archived_project_refuses_delete(world: World) -> None:
    fde, pid = seed_fde_project(world, "Ing03")
    doc, _ = _seed_document(world, pid)
    with world.root() as root:
        root.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (pid,))
    token = fde_token(world, fde, "ing03")
    enroll(world, token)
    with joined(world):
        res = _gated(world, "DELETE", f"/projects/{pid}/documents/{doc}", token, headers={"Idempotency-Key": key("op-ing03")})
        assert res.status_code == 409, res.text
    assert scalar(world, "SELECT deleted_at IS NULL FROM sbam.documents WHERE id=%s", (doc,)) is True


def test_ing04_revoked_session_commits_nothing(world: World) -> None:
    fde, pid = seed_fde_project(world, "Ing04")
    doc, _ = _seed_document(world, pid)
    token = fde_token(world, fde, "ing04")
    enroll(world, token)
    revoke_all(world, token)  # the SAME (now revoked) session replays its token
    with joined(world):
        k = key("op-ing04")
        res = _gated(world, "DELETE", f"/projects/{pid}/documents/{doc}", token, headers={"Idempotency-Key": k})
        assert res.status_code in {401, 404}, res.text
    assert scalar(world, "SELECT deleted_at IS NULL FROM sbam.documents WHERE id=%s", (doc,)) is True
    assert_no_command_evidence(world, "document_delete", k)


def test_ing05_retry_without_temporal_compensates_through_its_own_command(world: World) -> None:
    fde, pid = seed_fde_project(world, "Ing05")
    doc, ver = _seed_document(world, pid, "SCAN_FAILED")
    token = fde_token(world, fde, "ing05")
    enroll(world, token)
    with joined(world):
        k = key("op-ing05")
        res = _gated(world, "POST", f"/projects/{pid}/documents/{doc}/retry", token, headers={"Idempotency-Key": k})
        assert res.status_code == 503, res.text  # no Temporal in this fixture: the start fails
    assert_command_evidence(world, "document_retry", k)
    # the compensation ran as its own joined command: the version is retryable again
    assert scalar(world, "SELECT state FROM sbam.document_versions WHERE id=%s", (ver,)) == "SCAN_FAILED"
    assert (
        scalar(world, "SELECT count(*) FROM sbam.audit_log WHERE action='DOCUMENT_RETRY_UNDO_COMMAND'") >= 1
    )
