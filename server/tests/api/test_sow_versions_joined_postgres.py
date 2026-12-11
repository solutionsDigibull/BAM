# ruff: noqa: F811, E501
"""SOW edit-save and new-version on the joined command (real PostgreSQL).

Both are single-commit writers (`versions.save`, `new_version.start_new_version`) run under `commit_as_flush`:
the business rows, the SOW_EDITED / SOW_NEW_VERSION audit, the `<COMMAND>_COMMAND` audit, the lease and the journal
commit together or not at all. A refused business step (stale ETag, no approved SOW) answers its precise error and
commits only the security journal. The same key replayed is refused and writes nothing a second time.
"""

import copy
import json
import uuid
from pathlib import Path
from typing import Any

from joined_pg_harness import (
    World,
    _gated,
    assert_command_evidence,
    assert_no_command_evidence,
    enroll,
    fde_token,
    joined,
    key,
    scalar,
    seed_fde_project,
    world,  # noqa: F401
)
from sbam_api.core.ids import uuid7
from sbam_api.db.repository import TenantContext
from sbam_api.sow.service import Generation, record_generation
from sbam_api.sow.tiptap import to_tiptap
from sbam_contracts.pipeline import PipelineStage, PipelineStatus
from sbam_contracts.sow import SowDocument
from temporalio.service import RPCError, RPCStatusCode
from test_db_routing_on_postgres import TENANT_A
from test_pipeline_start_joined_postgres import _owner_sessions

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "sow" / "ms01_1_sow.json"
FDE_CITE = {"kind": "fde", "author": "Seed FDE", "date": "2026-01-01"}


def _structured() -> dict[str, Any]:
    """The MS01.1 SOW with every citation replaced by an FDE one (no OKF bundle is needed to resolve them)."""
    doc = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "citations" in node:
                node["citations"] = [dict(FDE_CITE)]
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(doc)
    return SowDocument.model_validate(doc).model_dump(mode="json")


def _setup(world: World, name: str, *, approved: bool = False, assigned: bool = True):  # type: ignore[no-untyped-def]
    fde, pid = seed_fde_project(world, name, assigned=assigned)
    kv = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.knowledge_versions(id,tenant_id,project_id,version,run_id,cognee_dataset,coverage,state,row_version) "
            "VALUES(%s,%s,%s,1,%s,'ds','{}'::jsonb,'READY',1)",
            (kv, TENANT_A, pid, uuid.uuid4()),
        )
    structured = _structured()
    with _owner_sessions(world)() as session:
        version = record_generation(
            session,
            TenantContext(TENANT_A, uuid.UUID(pid)),
            Generation(uuid7(), kv, structured, None),
            correlation_id="seed",
        )
        session.commit()
        v1 = version.id
    with world.root() as root:
        root.execute(
            "UPDATE sbam.projects SET state=%s WHERE id=%s",
            ("WORKFLOW_CREATED" if approved else "SOW_REVIEW", pid),
        )
        if approved:
            root.execute(
                "UPDATE sbam.sow_versions SET state='APPROVED', approved_by='seed' WHERE id=%s",
                (v1,),
            )
            root.execute(
                "UPDATE sbam.sows SET approved_version_id=%s WHERE project_id=%s", (v1, pid)
            )
    token = fde_token(world, fde, name.lower())
    enroll(world, token)
    return fde, pid, token, structured


def _etag(world: World, token: str, pid: str) -> str:
    res = _gated(world, "GET", f"/projects/{pid}/sow", token)
    assert res.status_code == 200, res.text
    return str(res.json()["etag"])


def _edited(structured: dict[str, Any]) -> dict[str, Any]:
    doc = copy.deepcopy(structured)
    doc["overview"][
        "objective"
    ] = "Let investors sign in with an OTP and complete KYC (edited by the FDE)."
    return to_tiptap(doc)


def _save(world: World, token: str, pid: str, tiptap: Any, k: str, if_match: str, base: int = 1):  # type: ignore[no-untyped-def]
    return _gated(
        world, "POST", f"/projects/{pid}/sow/versions", token,
        json={"content_tiptap": tiptap, "base_version": base},
        headers={"Idempotency-Key": k, "If-Match": if_match},
    )  # fmt: skip


def _new_version(world: World, token: str, pid: str, k: str, reason: str = "Add refunds"):  # type: ignore[no-untyped-def]
    return _gated(
        world, "POST", f"/projects/{pid}/sow/new-version", token,
        json={"reason": reason}, headers={"Idempotency-Key": k},
    )  # fmt: skip


def _versions(world: World, pid: str) -> int:
    return int(scalar(world, "SELECT count(*) FROM sbam.sow_versions WHERE project_id=%s", (pid,)))


def test_sv01_edit_save_commits_version_audit_pointer_lease_and_journal_together(
    world: World,
) -> None:
    _fde, pid, token, structured = _setup(world, "Sv01")
    with joined(world):
        k = key("op-sv01")
        res = _save(world, token, pid, _edited(structured), k, _etag(world, token, pid))
        assert res.status_code == 201, res.text
    assert res.json()["version"] == 2
    assert _versions(world, pid) == 2
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.sow_versions WHERE project_id=%s AND version=2 AND source='EDITED'",
            (pid,),
        )
        == 1
    )
    assert (
        scalar(
            world,
            "SELECT v.version FROM sbam.sows s JOIN sbam.sow_versions v ON v.id=s.current_version_id WHERE s.project_id=%s",
            (pid,),
        )
        == 2
    )
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SOW_EDITED' AND correlation_id=%s",
            (k,),
        )
        == 1
    )
    assert_command_evidence(world, "sow_version_save", k)


def test_sv02_stale_etag_is_a_precise_409_and_commits_only_the_journal(world: World) -> None:
    _fde, pid, token, structured = _setup(world, "Sv02")
    with joined(world):
        k = key("op-sv02")
        res = _save(world, token, pid, _edited(structured), k, '"999"')
        assert res.status_code == 409, res.text
    assert _versions(world, pid) == 1
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SOW_EDITED' AND correlation_id=%s",
            (k,),
        )
        == 0
    )
    assert_command_evidence(
        world, "sow_version_save", k
    )  # the refusal is journalled, the business step is not


def test_sv03_same_key_replayed_writes_nothing_a_second_time(world: World) -> None:
    _fde, pid, token, structured = _setup(world, "Sv03")
    with joined(world):
        k = key("op-sv03")
        etag = _etag(world, token, pid)
        assert _save(world, token, pid, _edited(structured), k, etag).status_code == 201
        again = _save(world, token, pid, _edited(structured), k, etag)
        assert again.status_code == 409, again.text
    assert _versions(world, pid) == 2
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SOW_EDITED' AND correlation_id=%s",
            (k,),
        )
        == 1
    )


def test_sv04_unassigned_fde_is_refused_and_writes_nothing(world: World) -> None:
    _fde, pid, token, structured = _setup(world, "Sv04", assigned=False)
    with joined(world):
        k = key("op-sv04")
        res = _save(world, token, pid, _edited(structured), k, '"1"')
        assert res.status_code in (401, 403, 404), res.text
    assert _versions(world, pid) == 1
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SOW_EDITED' AND correlation_id=%s",
            (k,),
        )
        == 0
    )


def test_nv01_new_version_commits_draft_project_state_audit_lease_and_journal_together(
    world: World,
) -> None:
    _fde, pid, token, _ = _setup(world, "Nv01", approved=True)
    with joined(world):
        k = key("op-nv01")
        res = _new_version(world, token, pid, k)
        assert res.status_code == 201, res.text
    assert res.json()["version"] == 2
    assert _versions(world, pid) == 2
    assert scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid,)) == "SOW_REVIEW"
    assert (
        scalar(
            world,
            "SELECT v.version FROM sbam.sows s JOIN sbam.sow_versions v ON v.id=s.current_version_id WHERE s.project_id=%s",
            (pid,),
        )
        == 2
    )
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SOW_NEW_VERSION' AND correlation_id=%s",
            (k,),
        )
        == 1
    )
    assert_command_evidence(world, "sow_new_version", k)


def test_nv02_without_an_approved_sow_is_409_and_commits_only_the_journal(world: World) -> None:
    _fde, pid, token, _ = _setup(world, "Nv02")
    with joined(world):
        k = key("op-nv02")
        res = _new_version(world, token, pid, k)
        assert res.status_code == 409, res.text
        assert res.json()["code"] == "NO_APPROVED_SOW"
    assert _versions(world, pid) == 1
    assert scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid,)) == "SOW_REVIEW"
    assert_command_evidence(world, "sow_new_version", k)


def test_nv03_an_open_draft_blocks_a_second_new_version(world: World) -> None:
    _fde, pid, token, _ = _setup(world, "Nv03", approved=True)
    with joined(world):
        assert _new_version(world, token, pid, key("op-nv03a")).status_code == 201
        res = _new_version(world, token, pid, key("op-nv03b"))
        assert res.status_code == 409, res.text
        assert res.json()["code"] == "DRAFT_EXISTS"
    assert _versions(world, pid) == 2


class FakePipeline:
    """A project pipeline workflow as the approve path sees it: the `status` query and the `sow_approved` signal."""

    def __init__(
        self, stage: PipelineStage = PipelineStage.WAIT_SOW_APPROVAL, signal_fails: bool = False
    ) -> None:
        self.stage, self.signal_fails = stage, signal_fails
        self.signals: list[tuple[str, Any]] = []

    def get_workflow_handle(self, id: str, **_: Any) -> "FakePipeline":
        return self

    async def query(self, name: str, **_: Any) -> PipelineStatus:
        assert name == "status"
        return PipelineStatus(stage=self.stage)

    async def signal(self, name: str, payload: Any, **_: Any) -> None:
        if self.signal_fails:
            raise RPCError("unavailable", RPCStatusCode.UNAVAILABLE, b"")
        self.signals.append((name, payload))


def _approve(world: World, token: str, pid: str, sha: str, k: str, number: int = 1):  # type: ignore[no-untyped-def]
    return _gated(
        world, "POST", f"/projects/{pid}/sow/versions/{number}/approve", token,
        json={"sha256": sha}, headers={"Idempotency-Key": k},
    )  # fmt: skip


def _approved_count(world: World, pid: str) -> int:
    return int(
        scalar(
            world,
            "SELECT count(*) FROM sbam.sow_versions WHERE project_id=%s AND state='APPROVED'",
            (pid,),
        )
    )


def _sha(world: World, pid: str) -> str:
    return str(
        scalar(
            world, "SELECT sha256 FROM sbam.sow_versions WHERE project_id=%s AND version=1", (pid,)
        )
    )


def test_ap01_approval_commits_first_then_the_pipeline_is_told_once(world: World) -> None:
    _fde, pid, token, _ = _setup(world, "Ap01")
    fake = FakePipeline()
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-ap01")
        res = _approve(world, token, pid, _sha(world, pid), k)
        assert res.status_code == 200, res.text
    assert _approved_count(world, pid) == 1
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.sows s JOIN sbam.sow_versions v ON v.id=s.approved_version_id WHERE s.project_id=%s AND v.state='APPROVED'",
            (pid,),
        )
        == 1
    )
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SOW_APPROVED' "
            "AND entity_id=(SELECT id::text FROM sbam.sow_versions WHERE project_id=%s AND version=1)",
            (pid,),
        )
        == 1
    )
    assert_command_evidence(world, "sow_approve", k)
    assert [name for name, _ in fake.signals] == ["sow_approved"]
    assert (
        scalar(
            world,
            "SELECT signal_sent_at IS NOT NULL FROM sbam.sow_versions WHERE project_id=%s AND version=1",
            (pid,),
        )
        is True
    )


def test_ap02_a_pipeline_that_is_not_waiting_refuses_before_anything_commits(world: World) -> None:
    _fde, pid, token, _ = _setup(world, "Ap02")
    fake = FakePipeline(stage=PipelineStage.INGEST)
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-ap02")
        res = _approve(world, token, pid, _sha(world, pid), k)
        assert res.status_code == 409, res.text
    assert _approved_count(world, pid) == 0
    assert fake.signals == []
    assert_no_command_evidence(world, "sow_approve", k)


def test_ap03_a_stale_hash_is_409_and_commits_only_the_journal(world: World) -> None:
    _fde, pid, token, _ = _setup(world, "Ap03")
    world.gated_app.state.temporal = FakePipeline()
    with joined(world):
        k = key("op-ap03")
        res = _approve(world, token, pid, "0" * 64, k)
        assert res.status_code == 409, res.text
    assert _approved_count(world, pid) == 0
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SOW_APPROVED' AND tenant_id=%s AND after->>'version'='1' AND correlation_id IS NOT NULL AND entity_id=(SELECT id::text FROM sbam.sow_versions WHERE project_id=%s AND version=1)",
            (TENANT_A, pid),
        )
        == 0
    )
    assert_command_evidence(world, "sow_approve", k)


def test_ap04_a_lost_signal_keeps_the_approval_and_a_retry_redelivers_it_once(world: World) -> None:
    _fde, pid, token, _ = _setup(world, "Ap04")
    sha = _sha(world, pid)
    world.gated_app.state.temporal = FakePipeline(signal_fails=True)
    with joined(world):
        res = _approve(world, token, pid, sha, key("op-ap04a"))
        assert res.status_code == 503, res.text
        assert _approved_count(world, pid) == 1  # the decision committed first, the telling failed
        assert (
            scalar(
                world,
                "SELECT signal_sent_at IS NULL FROM sbam.sow_versions WHERE project_id=%s AND version=1",
                (pid,),
            )
            is True
        )
        healthy = FakePipeline()
        world.gated_app.state.temporal = healthy
        again = _approve(world, token, pid, sha, key("op-ap04b"))
        assert again.status_code == 200, again.text
    assert [name for name, _ in healthy.signals] == ["sow_approved"]
    assert _approved_count(world, pid) == 1
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SOW_APPROVED' AND entity_id=(SELECT id::text FROM sbam.sow_versions WHERE project_id=%s AND version=1)",
            (pid,),
        )
        == 1
    )
    assert (
        scalar(
            world,
            "SELECT signal_sent_at IS NOT NULL FROM sbam.sow_versions WHERE project_id=%s AND version=1",
            (pid,),
        )
        is True
    )
