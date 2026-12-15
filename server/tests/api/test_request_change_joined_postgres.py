# ruff: noqa: F811, F401, E501, RUF059
"""START template (conditional start) on real PostgreSQL: the Request-change note on the joined command.

The note commits first (audit with the request key, 10-note limit and replay decided inside the command, lease,
journal). The outcome (QUEUED / apply workflow started / PARKED) is decided against the live build outside the
lock and written by its own joined command. A crash before the outcome leaves PROCESSING; the sweep parks it
once the apply workflow is not running."""

import asyncio
import uuid
from datetime import timedelta
from typing import Any

from joined_pg_harness import World, _gated, assert_command_evidence, joined, key, scalar, world
from sbam_contracts.build import BuildStage, SubSkillBuildStatus
from sbam_contracts.runs import build_workflow_id
from sbam_contracts.state_machines import SubSkillState
from sbam_workers import mirror
from temporalio.client import WorkflowExecutionStatus
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode
from test_isatvon_generate_joined_postgres import _seed
from test_pipeline_start_joined_postgres import _Handle, _owner_sessions


class FakeBuildAndApply:
    """A waiting SubSkillBuild (describe/query) and the deterministic-id RequestChangeApply start."""

    def __init__(
        self,
        pid: str,
        wf: uuid.UUID,
        sub: uuid.UUID,
        tenant: Any,
        waiting: bool = True,
        reject: bool = False,
    ) -> None:
        self.pid, self.wf, self.sub, self.tenant = pid, wf, sub, tenant
        self.waiting, self.reject = waiting, reject
        self.started: dict[str, Any] = {}
        self.running: set[str] = set()

    async def start_workflow(self, workflow: str, inp: Any, *, id: str, **_: Any) -> _Handle:
        if self.reject:
            raise RPCError("unavailable", RPCStatusCode.UNAVAILABLE, b"")
        if id in self.started:
            raise WorkflowAlreadyStartedError(id, workflow, run_id="r")
        self.started[id] = inp
        self.running.add(id)
        return _Handle("tmp-" + uuid.uuid4().hex[:12])

    def get_workflow_handle(self, id: str, **_: Any) -> "FakeBuildAndApply":
        self._id = id
        return self

    async def describe(self, **_: Any) -> Any:
        if self._id == build_workflow_id(self.sub, 1):
            return None
        if self._id in self.started:
            status = (
                WorkflowExecutionStatus.RUNNING
                if self._id in self.running
                else WorkflowExecutionStatus.COMPLETED
            )
            return type("D", (), {"run_id": "tmp-linked", "status": status})()
        raise RPCError("not found", RPCStatusCode.NOT_FOUND, b"")

    async def query(self, name: str, **_: Any) -> SubSkillBuildStatus:
        return SubSkillBuildStatus(
            tenant_id=self.tenant, project_id=uuid.UUID(self.pid), workflow_id=self.wf, sub_skill_id=self.sub, build_no=1,
            state=SubSkillState.NEEDS_FDE_REVIEW, stage=BuildStage.WAIT_RETRY, waiting_for_retry=self.waiting,
        )  # fmt: skip


def _setup(world: World, name: str, **fake_kw: Any):  # type: ignore[no-untyped-def]
    fde, pid, token, wf, subs = _seed(world, name, sub_states=("NEEDS_FDE_REVIEW",))
    tenant = scalar(world, "SELECT tenant_id FROM sbam.projects WHERE id=%s", (pid,))
    fake = FakeBuildAndApply(pid, wf, subs[0], tenant, **fake_kw)
    world.gated_app.state.temporal = fake
    return fde, pid, token, wf, subs[0], fake


def _note(world: World, token: str, pid: str, wf: uuid.UUID, sub: uuid.UUID, k: str, text: str = "the generated code is slow"):  # type: ignore[no-untyped-def]
    return _gated(
        world,
        "POST",
        f"/projects/{pid}/workflows/{wf}/request-change",
        token,
        json={"sub_skill_id": str(sub), "note": text},
        headers={"Idempotency-Key": k},
    )


def _outcomes(world: World, wf: uuid.UUID) -> list[str]:
    return [
        str(
            scalar(
                world,
                "SELECT after->>'status' FROM sbam.audit_log WHERE action='REQUEST_CHANGE_OUTCOME' AND entity_id=%s ORDER BY at, id LIMIT 1 OFFSET %s",
                (str(wf), i),
            )
        )
        for i in range(
            int(
                scalar(
                    world,
                    "SELECT count(*) FROM sbam.audit_log WHERE action='REQUEST_CHANGE_OUTCOME' AND entity_id=%s",
                    (str(wf),),
                )
            )
        )
    ]


def test_rc01_note_commits_first_then_the_apply_workflow_starts(world: World) -> None:
    fde, pid, token, wf, sub, fake = _setup(world, "Rc01")
    with joined(world):
        k = key("op-rc01")
        res = _note(world, token, pid, wf, sub, k)
        assert res.status_code == 202, res.text
    assert_command_evidence(world, "request_change_note", k)
    assert res.json()["run"] is not None and list(fake.started) == [f"request-change-{wf}"]
    assert (
        scalar(
            world,
            "SELECT after->>'project_id' FROM sbam.audit_log WHERE action='REQUEST_CHANGE_NOTE' AND entity_id=%s",
            (str(wf),),
        )
        == pid
    )


def test_rc02_same_key_replays_the_stored_note_without_a_second_start(world: World) -> None:
    fde, pid, token, wf, sub, fake = _setup(world, "Rc02")
    with joined(world):
        k = key("op-rc02")
        first = _note(world, token, pid, wf, sub, k)
        again = _note(world, token, pid, wf, sub, k)
    assert first.status_code == 202 and again.status_code == 202
    assert again.json()["note"]["id"] == first.json()["note"]["id"] and again.json()["run"] is None
    assert len(fake.started) == 1


def test_rc03_no_waiting_build_queues_the_note(world: World) -> None:
    fde, pid, token, wf, sub, fake = _setup(world, "Rc03", waiting=False)
    with joined(world):
        res = _note(world, token, pid, wf, sub, key("op-rc03"))
        assert res.status_code == 202, res.text
    assert res.json()["note"]["status"] == "QUEUED" and not fake.started


def test_rc04_a_rejected_start_parks_the_note_and_the_fde_resends(world: World) -> None:
    fde, pid, token, wf, sub, fake = _setup(world, "Rc04", reject=True)
    with joined(world):
        assert _note(world, token, pid, wf, sub, key("op-rc04")).status_code == 503
    assert _outcomes(world, wf) == ["PARKED"]


def test_rc06_concurrent_identical_key_notes_create_one_note_and_one_start(world: World) -> None:
    import threading

    fde, pid, token, wf, sub, fake = _setup(world, "Rc06")
    k = key("op-rc06")
    barrier, out, errors = threading.Barrier(4), [], []

    def go() -> None:
        try:
            barrier.wait(timeout=10)
            out.append(_note(world, token, pid, wf, sub, k))
        except BaseException as exc:
            errors.append(exc)

    with joined(world):
        threads = [threading.Thread(target=go) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        assert not errors, errors
        codes = sorted(r.status_code for r in out)
        assert (
            set(codes) <= {202, 409, 503} and 202 in codes
        ), codes  # a losing duplicate may be told to retry (lock contention / fake's duplicate-start reject)
        note_ids = {r.json()["note"]["id"] for r in out if r.status_code == 202}
        assert len(note_ids) == 1
        retried = _note(
            world, token, pid, wf, sub, k
        )  # the retry of a duplicate replays the same note
        assert retried.status_code == 202 and retried.json()["note"]["id"] in note_ids
    assert len(fake.started) == 1
    assert_command_evidence(world, "request_change_note", k)


def test_rc05_a_crash_before_the_outcome_is_parked_by_the_sweep_unless_the_workflow_runs(
    world: World,
) -> None:
    fde, pid, token, wf, sub, fake = _setup(world, "Rc05")
    with joined(world):
        assert _note(world, token, pid, wf, sub, key("op-rc05")).status_code == 202
    with world.root() as root:  # the apply workflow's outcome never arrived
        root.execute(
            "DELETE FROM sbam.audit_log WHERE action='REQUEST_CHANGE_OUTCOME' AND entity_id=%s",
            (str(wf),),
        )
    mirror.configure(_owner_sessions(world))
    asyncio.run(
        mirror.park_orphan_notes(fake, older_than=timedelta(0))
    )  # other tests' notes may be swept too
    assert _outcomes(world, wf) == []  # its apply workflow is still running: left alone
    fake.running.clear()  # the workflow is gone and left no outcome
    asyncio.run(mirror.park_orphan_notes(fake, older_than=timedelta(0)))
    assert _outcomes(world, wf) == ["PARKED"]
    asyncio.run(
        mirror.park_orphan_notes(fake, older_than=timedelta(0))
    )  # settled: no second outcome
    assert _outcomes(world, wf) == ["PARKED"]
