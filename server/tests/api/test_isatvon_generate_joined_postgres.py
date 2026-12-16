# ruff: noqa: E501
"""SIGNAL template on real PostgreSQL: isatvon `generate` on the joined command.

Commit (Sub-Skills VALID->BUILDING + GENERATE_REQUESTED audit with the signal key + journal) -> signal outside the
lock -> failure settled by the WORKFLOW (`signal_outcome`) -> compensate only when it says the signal had no effect;
the sweep re-sends the same key and never rolls back a delivered signal. The fake models the workflow's semantics
(single thread, outcome query, withdraw) exactly as `ProjectPipeline` implements them (proved on the real Temporal
server in tests/temporal/test_signal_withdraw.py)."""

import asyncio
import uuid
from datetime import timedelta
from typing import Any

import pytest
from joined_pg_harness import (
    World,
    _gated,
    as_temporal_client,
    assert_command_evidence,
    enroll,
    fde_token,
    joined,
    key,
    scalar,
    seed_fde_project,
    world,
)
from sbam_api.core.ids import uuid7
from sbam_workers import mirror
from sbam_workers.pipeline.project_pipeline import ProjectPipeline
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from temporalio.service import RPCError, RPCStatusCode
from test_pipeline_start_joined_postgres import _owner_sessions


class FakePipeline:
    """A waiting ProjectPipeline: the REAL handlers (`on_generate`, `on_withdraw`, `signal_outcome`) on a plain
    instance, so outcome semantics are the workflow's own. `deliver=False` drops signals (the crash / lost-signal case).
    """

    def __init__(
        self,
        deliver: bool = True,
        unreachable: bool = False,
        pid: str | None = None,
        stage: str = "WAIT_GENERATE",
    ) -> None:
        self.stage = stage
        self.pid = (
            pid  # the project this fake workflow belongs to; every other id is "unreachable" to it
        )
        self.wf = ProjectPipeline()
        self.deliver, self.unreachable = deliver, unreachable
        self.received: list[str] = []

    def get_workflow_handle(self, id: str, **_: Any) -> "FakePipeline":
        if self.pid is not None and id != f"pipeline-{self.pid}":
            return _Elsewhere()  # type: ignore[return-value]
        return self

    async def query(self, name: str, *args: Any, **_: Any) -> Any:
        if self.unreachable:
            raise RPCError("unavailable", RPCStatusCode.UNAVAILABLE, b"")
        if name == "signal_outcome":
            return self.wf.signal_outcome(args[0])
        if name == "status":
            from sbam_contracts.pipeline import PipelineStage, PipelineStatus

            return PipelineStatus(
                stage=PipelineStage[self.stage],
                waiting_for="rebuild_subskills" if self.stage == "WAIT_REBUILD" else "generate",
            )
        raise RPCError("no query", RPCStatusCode.NOT_FOUND, b"")

    async def signal(self, name: str, payload: Any = None, **_: Any) -> None:
        if self.unreachable:
            raise RPCError("unavailable", RPCStatusCode.UNAVAILABLE, b"")
        if name == "withdraw_signal":  # control plane: always processed
            self.wf.on_withdraw(payload)
        elif name == "generate" and self.deliver:
            self.received.append(payload.idempotency_key)
            self.wf.on_generate(payload)
        elif name == "rebuild_subskills" and self.deliver:
            self.received.append(payload.idempotency_key)
            self.wf.on_rebuild(payload)


class _Elsewhere:
    """Another test's project in the shared fixture: unreachable (unknown), so the sweep leaves it alone."""

    async def query(self, *a: Any, **k: Any) -> Any:
        raise RPCError("unavailable", RPCStatusCode.UNAVAILABLE, b"")

    async def signal(self, *a: Any, **k: Any) -> None:
        raise RPCError("unavailable", RPCStatusCode.UNAVAILABLE, b"")


def _seed(
    world: World,
    name: str,
    wf_state: str = "ISATVON_REVIEW",
    sub_states: tuple[str, ...] = ("VALID", "VALID"),
) -> Any:
    """FDE + project + approved SOW + ISATVON_REVIEW workflow + 2 VALID Sub-Skills + the pipeline's run row."""
    from sbam_api.isatvon.models import MacroSkill, SubSkill
    from sbam_api.knowledge.models import KnowledgeVersion
    from sbam_api.sow.models import Sow, SowVersion
    from sbam_api.temporal.models import TemporalRun
    from sbam_api.workflows.models import Workflow
    from sqlalchemy.orm import Session

    fde, pid = seed_fde_project(world, name)
    url = make_url(world.dsn).set(drivername="postgresql+psycopg", database=world.database)
    engine = create_engine(url.render_as_string(hide_password=False))
    project = uuid.UUID(pid)
    tenant = scalar(world, "SELECT tenant_id FROM sbam.projects WHERE id=%s", (pid,))
    with Session(engine) as s:
        kv = KnowledgeVersion(
            id=uuid7(),
            tenant_id=tenant,
            project_id=project,
            version=1,
            run_id=uuid7(),
            cognee_dataset="ds",
            coverage={},
        )
        kv.state = "READY"
        s.add(kv)
        s.flush()
        sow = Sow(id=uuid7(), tenant_id=tenant, project_id=project)
        s.add(sow)
        s.flush()
        sv = SowVersion(
            id=uuid7(),
            tenant_id=tenant,
            project_id=project,
            sow_id=sow.id,
            version=1,
            source="GENERATED",
            run_id=uuid7(),
            knowledge_version_id=kv.id,
            structured={},
            sha256="a" * 64,
            created_by="t",
        )
        sv.state = "APPROVED"
        s.add(sv)
        s.flush()
        sow.current_version_id = sow.approved_version_id = sv.id
        wf = Workflow(
            id=uuid7(),
            tenant_id=tenant,
            project_id=project,
            sow_version_id=sv.id,
            major=1,
            version="1.0.0",
            name="W",
            created_by="SYSTEM",
        )
        wf.state = wf_state
        s.add(wf)
        s.flush()
        macro = MacroSkill(
            id=uuid7(),
            tenant_id=tenant,
            project_id=project,
            workflow_id=wf.id,
            sow_version_id=sv.id,
            macro_category="X",
            name="M",
            description="d",
            order=1,
            sow_refs=[],
            agent_ref=None,
            validation_errors=[],
        )
        macro.state = "PENDING"
        s.add(macro)
        s.flush()
        subs = []
        for n, sub_state in enumerate(sub_states, start=1):
            sub = SubSkill(
                id=uuid7(),
                tenant_id=tenant,
                project_id=project,
                macro_skill_id=macro.id,
                workflow_id=wf.id,
                skill_id=f"S{n}",
                skill_name=f"S{n}",
                order=n,
                isatvon={},
                isatvon_framework_version="1.4",
                sow_refs=[],
                validation_errors=[],
                content_sha256="b" * 64,
            )
            sub.state = sub_state
            s.add(sub)
            subs.append(sub.id)
        s.add(
            TemporalRun(
                id=uuid7(),
                tenant_id=tenant,
                project_id=project,
                temporal_workflow_id=f"pipeline-{pid}",
                temporal_run_id="r1",
                type="ProjectPipeline",
                task_queue="ingest",
                subject_type="project",
                subject_id=project,
                state="RUNNING",
                current_stage="WAIT_GENERATE" if wf_state == "ISATVON_REVIEW" else "WAIT_REBUILD",
            )
        )
        s.commit()
        wf_id = wf.id
    engine.dispose()
    token = fde_token(world, fde, name.lower())
    enroll(world, token)
    return fde, pid, token, wf_id, subs


def _states(world: World, subs: list[uuid.UUID]) -> list[str]:
    return [str(scalar(world, "SELECT state FROM sbam.sub_skills WHERE id=%s", (s,))) for s in subs]


@pytest.fixture(autouse=True)
def _no_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    # the skill-runtime registry prerequisite is orthogonal to the signal invariants under test
    monkeypatch.setattr("sbam_api.isatvon.generate.require_build_prerequisites", lambda _s: None)
    monkeypatch.setattr("sbam_api.isatvon.rebuild.require_build_prerequisites", lambda _s: None)


def _generate(world: World, token: str, pid: str, wf: uuid.UUID, k: str):  # type: ignore[no-untyped-def]
    return _gated(
        world,
        "POST",
        f"/projects/{pid}/workflows/{wf}/generate",
        token,
        json={},
        headers={"Idempotency-Key": k},
    )


def test_gen01_commit_first_then_signal_with_the_audited_key(world: World) -> None:
    _fde, pid, token, wf, subs = _seed(world, "Gen01")
    fake = FakePipeline(pid=pid)
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-gen01")
        res = _generate(world, token, pid, wf, k)
        assert res.status_code == 202, res.text
    assert _states(world, subs) == ["BUILDING", "BUILDING"]
    assert_command_evidence(world, "isatvon_generate", k)
    signal_key = scalar(
        world,
        "SELECT after->>'signal_key' FROM sbam.audit_log WHERE action='GENERATE_REQUESTED' AND entity_id=%s",
        (str(wf),),
    )
    assert fake.received == [signal_key] and fake.wf.signal_outcome(signal_key) == "applied"


def test_gen02_a_delivered_signal_is_never_rolled_back_even_if_the_sweep_races(
    world: World,
) -> None:
    """The dangerous case: the signal WAS applied, but the API call failed after delivery. The workflow's outcome
    says applied => no compensation, no DB(VALID)/workflow(building) split."""
    _fde, pid, token, wf, subs = _seed(world, "Gen02")
    fake = FakePipeline(pid=pid)
    world.gated_app.state.temporal = fake
    with joined(world):
        assert _generate(world, token, pid, wf, key("op-gen02")).status_code == 202
    signal_key = fake.received[0]
    mirror.configure(_owner_sessions(world))
    assert (
        asyncio.run(mirror.resend_orphan_signals(as_temporal_client(fake), older_than=timedelta(0)))
        == 0
    )  # applied => settled, nothing done
    assert _states(world, subs) == ["BUILDING", "BUILDING"]
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='GENERATE_REQUESTED_SETTLED' AND after->>'signal_key'=%s",
            (signal_key,),
        )
        == 1
    )
    assert fake.received == [signal_key]  # no re-send of an applied signal


def test_gen03_lost_signal_is_resent_with_the_same_key_once_applied(world: World) -> None:
    _fde, pid, token, wf, subs = _seed(world, "Gen03")
    lossy = FakePipeline(
        deliver=False, pid=pid
    )  # the signal is lost in transit (or the process died before sending)
    world.gated_app.state.temporal = lossy
    with joined(world):
        assert _generate(world, token, pid, wf, key("op-gen03")).status_code == 202
    assert _states(world, subs) == ["BUILDING", "BUILDING"] and lossy.received == []
    signal_key = scalar(
        world,
        "SELECT after->>'signal_key' FROM sbam.audit_log WHERE action='GENERATE_REQUESTED' AND entity_id=%s",
        (str(wf),),
    )
    mirror.configure(_owner_sessions(world))
    healthy = FakePipeline(pid=pid)
    assert (
        asyncio.run(
            mirror.resend_orphan_signals(as_temporal_client(healthy), older_than=timedelta(0))
        )
        >= 1
    )
    assert healthy.received == [signal_key] and healthy.wf.signal_outcome(signal_key) == "applied"
    asyncio.run(
        mirror.resend_orphan_signals(as_temporal_client(healthy), older_than=timedelta(0))
    )  # idempotent: now applied => settled
    assert healthy.received == [signal_key]
    assert _states(world, subs) == ["BUILDING", "BUILDING"]


def test_gen04_a_signal_the_workflow_never_took_is_compensated_only_after_it_withdraws_it(
    world: World,
) -> None:
    fde, pid, token, wf, subs = _seed(world, "Gen04")
    lossy = FakePipeline(deliver=False, pid=pid)
    world.gated_app.state.temporal = lossy
    with joined(world):
        assert _generate(world, token, pid, wf, key("op-gen04")).status_code == 202
    signal_key = scalar(
        world,
        "SELECT after->>'signal_key' FROM sbam.audit_log WHERE action='GENERATE_REQUESTED' AND entity_id=%s",
        (str(wf),),
    )
    mirror.configure(_owner_sessions(world))
    for _ in range(
        mirror.MAX_START_ATTEMPTS + 2
    ):  # re-sends are dropped: bounded, then the workflow withdraws it
        asyncio.run(
            mirror.resend_orphan_signals(as_temporal_client(lossy), older_than=timedelta(0))
        )
    assert lossy.wf.signal_outcome(signal_key) == "withdrawn"
    assert _states(world, subs) == ["VALID", "VALID"]  # compensated: DB agrees with the workflow
    lossy.wf.on_generate(
        __import__("sbam_contracts.pipeline", fromlist=["Generate"]).Generate(
            sub_skill_ids=[], idempotency_key=signal_key, actor_id=str(fde)
        )
    )
    assert lossy.wf.generate is None  # a late delivery of the withdrawn signal has no effect


def test_gen05_unreachable_temporal_is_unknown_never_compensated(world: World) -> None:
    _fde, pid, token, wf, subs = _seed(world, "Gen05")
    down = FakePipeline(unreachable=True, pid=pid)
    world.gated_app.state.temporal = down
    with joined(world):
        assert _generate(world, token, pid, wf, key("op-gen05")).status_code == 503
    assert _states(world, subs) == [
        "BUILDING",
        "BUILDING",
    ]  # committed, left for the sweep: no guess
    mirror.configure(_owner_sessions(world))
    asyncio.run(mirror.resend_orphan_signals(as_temporal_client(down), older_than=timedelta(0)))
    assert _states(world, subs) == ["BUILDING", "BUILDING"]


def _rebuild(world: World, token: str, pid: str, wf: uuid.UUID, k: str):  # type: ignore[no-untyped-def]
    return _gated(
        world,
        "POST",
        f"/projects/{pid}/workflows/{wf}/rebuild",
        token,
        json={},
        headers={"Idempotency-Key": k},
    )


_REVIEW = ("NEEDS_FDE_REVIEW", "DEPENDENCY_FAILED")


def test_reb01_rebuild_commits_first_then_signals_with_the_audited_key(world: World) -> None:
    _fde, pid, token, wf, subs = _seed(world, "Reb01", "NEEDS_FDE_REVIEW", _REVIEW)
    fake = FakePipeline(pid=pid, stage="WAIT_REBUILD")
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-reb01")
        res = _rebuild(world, token, pid, wf, k)
        assert res.status_code == 202, res.text
    assert _states(world, subs) == ["BUILDING", "BUILDING"]
    assert_command_evidence(world, "isatvon_rebuild", k)
    signal_key = scalar(
        world,
        "SELECT after->>'signal_key' FROM sbam.audit_log WHERE action='REBUILD_REQUESTED' AND entity_id=%s",
        (str(wf),),
    )
    assert fake.received == [signal_key] and fake.wf.signal_outcome(signal_key) == "applied"


def test_reb02_a_withdrawn_rebuild_returns_each_sub_skill_to_the_state_it_left(
    world: World,
) -> None:
    _fde, pid, token, wf, subs = _seed(world, "Reb02", "NEEDS_FDE_REVIEW", _REVIEW)
    lossy = FakePipeline(deliver=False, pid=pid, stage="WAIT_REBUILD")
    world.gated_app.state.temporal = lossy
    with joined(world):
        assert _rebuild(world, token, pid, wf, key("op-reb02")).status_code == 202
    signal_key = scalar(
        world,
        "SELECT after->>'signal_key' FROM sbam.audit_log WHERE action='REBUILD_REQUESTED' AND entity_id=%s",
        (str(wf),),
    )
    assert _states(world, subs) == ["BUILDING", "BUILDING"]
    mirror.configure(_owner_sessions(world))
    for _ in range(mirror.MAX_START_ATTEMPTS + 2):
        asyncio.run(
            mirror.resend_orphan_signals(as_temporal_client(lossy), older_than=timedelta(0))
        )
    assert lossy.wf.signal_outcome(signal_key) == "withdrawn"
    assert _states(world, subs) == [
        "NEEDS_FDE_REVIEW",
        "DEPENDENCY_FAILED",
    ]  # exactly where each came from, not VALID


def test_reb03_a_rebuild_the_workflow_took_is_not_rolled_back_by_the_sweep(world: World) -> None:
    _fde, pid, token, wf, subs = _seed(world, "Reb03", "NEEDS_FDE_REVIEW", _REVIEW)
    fake = FakePipeline(pid=pid, stage="WAIT_REBUILD")
    world.gated_app.state.temporal = fake
    with joined(world):
        assert _rebuild(world, token, pid, wf, key("op-reb03")).status_code == 202
    mirror.configure(_owner_sessions(world))
    asyncio.run(mirror.resend_orphan_signals(as_temporal_client(fake), older_than=timedelta(0)))
    assert _states(world, subs) == ["BUILDING", "BUILDING"] and len(fake.received) == 1
