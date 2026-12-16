# ruff: noqa: E501, RUF059
"""Patch generate (`POST W/patch/generate`, #990) on the joined command: COMMIT-FIRST IRREVERSIBLE-DECISION,
replace-start sub-case (same variant and sweep as request-change new-version)."""

import asyncio
import json
import uuid
from datetime import timedelta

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
from sbam_contracts.pipeline import PipelineStage
from sbam_workers import mirror
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from temporalio.common import WorkflowIDConflictPolicy
from test_isatvon_generate_joined_postgres import _seed
from test_pipeline_start_joined_postgres import _owner_sessions
from test_request_change_new_version_joined_postgres import FakePipelineTemporal


def _open_patch(world: World, name: str, sub_state: str = "VALID"):  # type: ignore[no-untyped-def]
    """A BUILDING Workflow with an open PATCH (the newest WORKFLOW_PATCH_STARTED names version 1.0.1)."""
    fde, pid, token, wf, subs = _seed(world, name, wf_state="BUILDING", sub_states=(sub_state,))
    after = {"next_version": "1.0.1", "sub_skill_ids": [str(subs[0])]}
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at) "
            "VALUES(%s,(SELECT tenant_id FROM sbam.projects WHERE id=%s),%s,'WORKFLOW_PATCH_STARTED','workflow',%s,%s::jsonb,'seed',now() - interval '1 hour')",
            (uuid.uuid4(), pid, str(fde), str(wf), json.dumps(after)),
        )
    return fde, pid, token, wf, subs[0]


def _generate(world: World, token: str, pid: str, wf: uuid.UUID, k: str):  # type: ignore[no-untyped-def]
    return _gated(
        world,
        "POST",
        f"/projects/{pid}/workflows/{wf}/patch/generate",
        token,
        headers={"Idempotency-Key": k},
    )


def _sub(world: World, sub: uuid.UUID) -> str:
    return str(scalar(world, "SELECT state FROM sbam.sub_skills WHERE id=%s", (str(sub),)))


def _run_id(world: World, wf: uuid.UUID) -> str:
    return str(
        scalar(
            world,
            "SELECT after->>'run_id' FROM sbam.audit_log WHERE action='WORKFLOW_PATCH_GENERATED' AND entity_id=%s",
            (str(wf),),
        )
    )


def test_pg01_commit_first_then_one_replace_call(world: World) -> None:
    fde, pid, token, wf, sub = _open_patch(world, "Pg01")
    fake = FakePipelineTemporal(live_stage=PipelineStage.WAIT_GENERATE)
    fake.seed_live(pid)
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-pg01")
        res = _generate(world, token, pid, wf, k)
        assert res.status_code == 202, res.text
    run_id = res.json()["run"]["id"]
    assert_command_evidence(world, "workflow_patch_generate", k)
    assert _sub(world, sub) == "BUILDING"
    assert (
        len(fake.starts) == 1
        and fake.starts[0][2] == WorkflowIDConflictPolicy.TERMINATE_EXISTING
        and fake.replaced == ["r1"]
    )
    assert fake.starts[0][1].run_id == uuid.UUID(run_id) == uuid.UUID(_run_id(world, wf))
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (run_id,)) == 1


def test_pg02_refused_start_keeps_the_patch_then_the_sweep_redrives_and_bounded_abandon_frees_it(
    world: World,
) -> None:
    fde, pid, token, wf, sub = _open_patch(world, "Pg02")
    fake = FakePipelineTemporal(live_stage=PipelineStage.WAIT_GENERATE)
    fake.seed_live(pid)
    fake.reject = True
    world.gated_app.state.temporal = fake
    with joined(world):
        assert _generate(world, token, pid, wf, key("op-pg02")).status_code == 503
    assert _sub(world, sub) == "BUILDING"  # not rolled back
    run_id = _run_id(world, wf)
    mirror.configure(_owner_sessions(world))
    for _ in range(mirror.MAX_START_ATTEMPTS + 2):
        asyncio.run(
            mirror.redrive_orphan_new_versions(as_temporal_client(fake), older_than=timedelta(0))
        )
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='WORKFLOW_PATCH_GENERATED_ABANDONED' AND after->>'run_id'=%s",
            (run_id,),
        )
        == 1
    )
    assert _sub(world, sub) == "VALID"  # generatable again through the open-patch flow
    fake.reject = False
    with joined(world):
        assert _generate(world, token, pid, wf, key("op-pg02b")).status_code == 202


def test_pg03_a_lost_response_is_redriven_with_the_committed_run_id(world: World) -> None:
    fde, pid, token, wf, sub = _open_patch(world, "Pg03")
    fake = FakePipelineTemporal(live_stage=PipelineStage.WAIT_GENERATE)
    fake.seed_live(pid)
    fake.reject = True
    world.gated_app.state.temporal = fake
    with joined(world):
        assert _generate(world, token, pid, wf, key("op-pg03")).status_code == 503
    run_id = _run_id(world, wf)
    fake.reject = False
    mirror.configure(_owner_sessions(world))
    assert (
        asyncio.run(
            mirror.redrive_orphan_new_versions(as_temporal_client(fake), older_than=timedelta(0))
        )
        >= 1
    )
    assert fake.starts[-1][1].run_id == uuid.UUID(run_id) and fake.replaced == ["r1"]
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (run_id,)) == 1


def test_pg04_a_sub_skill_that_is_not_valid_is_a_409_and_nothing_starts(world: World) -> None:
    fde, pid, token, wf, sub = _open_patch(world, "Pg04", sub_state="INVALID")
    fake = FakePipelineTemporal(live_stage=PipelineStage.WAIT_GENERATE)
    world.gated_app.state.temporal = fake
    with joined(world):
        assert _generate(world, token, pid, wf, key("op-pg04")).status_code == 409
    assert _sub(world, sub) == "INVALID" and not fake.starts
