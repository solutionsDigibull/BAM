# ruff: noqa: E501, RUF059
"""COMMIT-FIRST IRREVERSIBLE-DECISION, replace-start sub-case, on real PostgreSQL: request-change NEW-VERSION.

Opening the PATCH version moves the Workflow / Sub-Skills out of FROZEN (nothing reverses it), so it is never rolled back.
One joined command commits the moves + audit (server run id, restart inputs) -> the pipeline is REPLACED by ONE Temporal
call (start under the deterministic id with TERMINATE_EXISTING; never an API-side terminate then a separate start) -> a
refused start leaves the patch open and the sweep re-drives the SAME replace (bounded), then abandons: the Sub-Skills go
back to VALID so the open-patch flow (`patch/generate`) is the FDE's recovery."""

import asyncio
import uuid
from datetime import timedelta
from typing import Any

from joined_pg_harness import (
    World,
    _gated,
    as_temporal_client,
    assert_command_evidence,
    joined,
    key,
    scalar,
    world,
)
from sbam_api.core.ids import uuid7
from sbam_contracts.pipeline import PipelineStage, PipelineStatus
from sbam_contracts.request_change import ChangeNoteStatus
from sbam_workers import mirror
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from temporalio.client import WorkflowExecutionStatus
from temporalio.common import WorkflowIDConflictPolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode
from test_isatvon_generate_joined_postgres import _seed
from test_pipeline_start_joined_postgres import _Handle, _owner_sessions


class FakePipelineTemporal:
    """The project pipeline under its deterministic id. `start_workflow` honours the conflict policy atomically:
    TERMINATE_EXISTING replaces the live run in the SAME call. A separate `terminate` is a test failure.
    """

    def __init__(self, live_stage: PipelineStage | None = None, reject: bool = False) -> None:
        self.live: dict[str, str] = {}  # workflow id -> temporal run id
        self.stage = live_stage
        self.reject = reject
        self.starts: list[tuple[str, Any, WorkflowIDConflictPolicy]] = []
        self.replaced: list[str] = []

    def seed_live(
        self, pid: str, temporal_run_id: str = "r1"
    ) -> None:  # "r1": the run row `_seed` records
        self.live[f"pipeline-{pid}"] = temporal_run_id

    async def start_workflow(
        self, workflow: str, inp: Any, *, id: str, id_conflict_policy: Any = None, **_: Any
    ) -> _Handle:
        if self.reject:
            raise RPCError("unavailable", RPCStatusCode.UNAVAILABLE, b"")
        if id in self.live:
            if id_conflict_policy != WorkflowIDConflictPolicy.TERMINATE_EXISTING:
                raise WorkflowAlreadyStartedError(id, workflow, run_id="r")
            self.replaced.append(self.live[id])
        run = "new-" + uuid.uuid4().hex[:10]
        self.live[id] = run
        self.stage = PipelineStage.BUILD_SCHEMA_SQL
        self.starts.append((id, inp, id_conflict_policy))
        return _Handle(run)

    def get_workflow_handle(self, id: str, **_: Any) -> "FakePipelineTemporal":
        self._id = id
        return self

    async def terminate(self, *a: Any, **k: Any) -> None:
        raise AssertionError(
            "an API-side terminate is forbidden: the replace is ONE start with TERMINATE_EXISTING"
        )

    async def query(self, name: str, **_: Any) -> PipelineStatus:
        if name == "status" and self._id in self.live and self.stage is not None:
            return PipelineStatus(stage=self.stage, waiting_for=None)
        raise RPCError("not found", RPCStatusCode.NOT_FOUND, b"")

    async def describe(self, **_: Any) -> Any:
        if self._id not in self.live:
            raise RPCError("not found", RPCStatusCode.NOT_FOUND, b"")
        return type(
            "D", (), {"run_id": self.live[self._id], "status": WorkflowExecutionStatus.RUNNING}
        )()


def _frozen(world: World, name: str):  # type: ignore[no-untyped-def]
    """A FROZEN Workflow with one FROZEN Sub-Skill and one QUEUED change note for its current version."""
    from sbam_api.request_change import notes

    fde, pid, token, wf, subs = _seed(world, name, wf_state="FROZEN", sub_states=("FROZEN",))
    tenant = scalar(world, "SELECT tenant_id FROM sbam.projects WHERE id=%s", (pid,))
    url = make_url(world.dsn).set(drivername="postgresql+psycopg", database=world.database)
    engine = create_engine(url.render_as_string(hide_password=False))
    with Session(engine) as s:
        note_id = notes.record_note(
            s,
            tenant_id=tenant,
            actor_id=str(fde),
            workflow_id=wf,
            sub_skill_id=subs[0],
            version="1.0.0",
            text="tune it",
            key="seed-" + uuid.uuid4().hex[:8],
            correlation_id="seed",
            project_id=uuid.UUID(pid),
        )
        notes.record_outcome(
            s,
            tenant_id=tenant,
            workflow_id=wf,
            note_id=note_id,
            status=ChangeNoteStatus.QUEUED,
            reason="queued",
            correlation_id="seed",
        )
        s.commit()
    engine.dispose()
    return fde, pid, token, wf, subs[0]


def _open(world: World, token: str, pid: str, wf: uuid.UUID, k: str):  # type: ignore[no-untyped-def]
    return _gated(
        world,
        "POST",
        f"/projects/{pid}/workflows/{wf}/request-change/new-version",
        token,
        headers={"Idempotency-Key": k},
    )


def _states(world: World, wf: uuid.UUID, sub: uuid.UUID) -> tuple[str, str]:
    return str(scalar(world, "SELECT state FROM sbam.workflows WHERE id=%s", (str(wf),))), str(
        scalar(world, "SELECT state FROM sbam.sub_skills WHERE id=%s", (str(sub),))
    )


def _audit(world: World, action: str, run_id: str) -> int:
    return int(
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND after->>'run_id'=%s",
            (action, run_id),
        )
    )


def test_nv01_commit_first_then_one_replace_call_ends_the_waiting_pipeline(world: World) -> None:
    fde, pid, token, wf, sub = _frozen(world, "Nv01")
    fake = FakePipelineTemporal(live_stage=PipelineStage.WAIT_GENERATE)
    fake.seed_live(pid)
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-nv01")
        res = _open(world, token, pid, wf, k)
        assert res.status_code == 202, res.text
    run_id = res.json()["run"]["id"]
    assert_command_evidence(world, "request_change_new_version", k)
    assert _states(world, wf, sub) == ("BUILDING", "BUILDING")
    assert (
        len(fake.starts) == 1 and fake.starts[0][2] == WorkflowIDConflictPolicy.TERMINATE_EXISTING
    )
    assert fake.replaced == ["r1"] and fake.starts[0][1].run_id == uuid.UUID(
        run_id
    )  # the committed id is the input's
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (run_id,)) == 1
    assert _audit(world, "REQUEST_CHANGE_NEW_VERSION", run_id) == 1


def test_nv02_a_working_pipeline_is_never_replaced_and_nothing_is_written(world: World) -> None:
    fde, pid, token, wf, sub = _frozen(world, "Nv02")
    fake = FakePipelineTemporal(live_stage=PipelineStage.BUILD_SCHEMA_SQL)
    fake.seed_live(pid)
    world.gated_app.state.temporal = fake
    with joined(world):
        assert _open(world, token, pid, wf, key("op-nv02")).status_code == 409
    assert _states(world, wf, sub) == ("FROZEN", "FROZEN") and not fake.starts


def test_nv03_refused_start_leaves_the_patch_open_and_the_sweep_redrives_the_same_replace(
    world: World,
) -> None:
    fde, pid, token, wf, sub = _frozen(world, "Nv03")
    fake = FakePipelineTemporal(live_stage=PipelineStage.WAIT_GENERATE)
    fake.seed_live(pid)
    fake.reject = True
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-nv03")
        assert _open(world, token, pid, wf, k).status_code == 503
        assert (
            _open(world, token, pid, wf, k).status_code == 409
        )  # a re-press is refused: the SWEEP owns recovery
    assert _states(world, wf, sub) == ("BUILDING", "BUILDING")  # NEVER rolled back
    run_id = str(
        scalar(
            world,
            "SELECT after->>'run_id' FROM sbam.audit_log WHERE action='REQUEST_CHANGE_NEW_VERSION' AND entity_id=%s",
            (str(wf),),
        )
    )
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (run_id,)) == 0
    fake.reject = False
    mirror.configure(_owner_sessions(world))
    assert (
        asyncio.run(
            mirror.redrive_orphan_new_versions(as_temporal_client(fake), older_than=timedelta(0))
        )
        >= 1
    )
    assert fake.replaced == ["r1"] and fake.starts[-1][1].run_id == uuid.UUID(
        run_id
    )  # the SAME run id, ONE replace call
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (run_id,)) == 1


def test_nv04_crash_after_the_replace_started_links_it_instead_of_restarting(world: World) -> None:
    fde, pid, token, wf, sub = _frozen(world, "Nv04")
    fake = FakePipelineTemporal(live_stage=PipelineStage.WAIT_GENERATE)
    fake.reject = True
    world.gated_app.state.temporal = fake
    with joined(world):
        assert _open(world, token, pid, wf, key("op-nv04")).status_code == 503
    fake.reject = False
    fake.live[f"pipeline-{pid}"] = (
        "ours-unrecorded"  # Temporal DID start it; the process died before recording the run
    )
    mirror.configure(_owner_sessions(world))
    asyncio.run(
        mirror.redrive_orphan_new_versions(as_temporal_client(fake), older_than=timedelta(0))
    )
    assert not fake.starts and not fake.replaced  # linked, not restarted
    run_id = str(
        scalar(
            world,
            "SELECT after->>'run_id' FROM sbam.audit_log WHERE action='REQUEST_CHANGE_NEW_VERSION' AND entity_id=%s",
            (str(wf),),
        )
    )
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (run_id,)) == 1


def test_nv05_bounded_then_abandoned_without_rollback_and_the_open_patch_flow_recovers(
    world: World,
) -> None:
    from sbam_api.db.repository import TenantContext
    from sbam_api.versioning.patch_generate import open_patch
    from sbam_api.workflows.repository import WorkflowRepository

    fde, pid, token, wf, sub = _frozen(world, "Nv05")
    fake = FakePipelineTemporal(live_stage=PipelineStage.WAIT_GENERATE)
    fake.seed_live(pid)
    fake.reject = True
    world.gated_app.state.temporal = fake
    with joined(world):
        assert _open(world, token, pid, wf, key("op-nv05")).status_code == 503
    run_id = str(
        scalar(
            world,
            "SELECT after->>'run_id' FROM sbam.audit_log WHERE action='REQUEST_CHANGE_NEW_VERSION' AND entity_id=%s",
            (str(wf),),
        )
    )
    mirror.configure(_owner_sessions(world))
    for _ in range(mirror.MAX_START_ATTEMPTS + 2):
        asyncio.run(
            mirror.redrive_orphan_new_versions(as_temporal_client(fake), older_than=timedelta(0))
        )
    assert _audit(world, "REQUEST_CHANGE_NEW_VERSION_ABANDONED", run_id) == 1
    assert _states(world, wf, sub) == (
        "BUILDING",
        "VALID",
    )  # the patch is still open; only the Sub-Skill is startable again
    tenant = scalar(world, "SELECT tenant_id FROM sbam.projects WHERE id=%s", (pid,))
    url = make_url(world.dsn).set(drivername="postgresql+psycopg", database=world.database)
    engine = create_engine(url.render_as_string(hide_password=False))
    with Session(engine) as s:
        ctx = TenantContext(tenant, uuid.UUID(pid))
        workflow = WorkflowRepository(s, ctx).get(wf)
        assert workflow is not None
        found = open_patch(s, ctx, workflow)
    engine.dispose()
    assert found is not None and found[1] == [
        sub
    ]  # #990 `patch/generate` can take it from here: the FDE's recovery terminal
