# ruff: noqa: F811, F401, E501, RUF059
"""START template on real PostgreSQL: the relevance rescore (advice only) on the joined command."""

import uuid

from joined_pg_harness import (
    World,
    _gated,
    assert_command_evidence,
    enroll,
    fde_token,
    joined,
    key,
    scalar,
    seed_fde_project,
    world,
)  # fmt: skip
from sbam_contracts.pipeline import PipelineStage
from temporalio.common import WorkflowIDConflictPolicy
from test_request_change_new_version_joined_postgres import FakePipelineTemporal


def _setup(world: World, name: str, goal: str | None = "Reach the goal"):  # type: ignore[no-untyped-def]
    fde, pid = seed_fde_project(world, name)
    with world.root() as root:
        root.execute("UPDATE sbam.projects SET goal=%s WHERE id=%s", (goal, pid))
    token = fde_token(world, fde, name.lower())
    enroll(world, token)
    return fde, pid, token


def _rescore(world: World, token: str, pid: str, k: str):  # type: ignore[no-untyped-def]
    return _gated(
        world,
        "POST",
        f"/projects/{pid}/documents/relevance/rescore",
        token,
        headers={"Idempotency-Key": k},
    )


def test_rs01_commit_first_then_one_terminate_existing_start(world: World) -> None:
    fde, pid, token = _setup(world, "Rs01")
    fake = FakePipelineTemporal()
    fake.live[f"relevance-{pid}"] = "old"  # a rescore already running: the latest goal wins
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-rs01")
        res = _rescore(world, token, pid, k)
        assert res.status_code == 202, res.text
    run_id = res.json()["run"]["id"]
    assert_command_evidence(world, "documents_relevance_rescore", k)
    assert fake.starts[0][2] == WorkflowIDConflictPolicy.TERMINATE_EXISTING and fake.replaced == [
        "old"
    ]
    assert fake.starts[0][1].run_id == uuid.UUID(run_id)
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='RELEVANCE_RESCORE_REQUESTED' AND after->>'run_id'=%s",
            (run_id,),
        )
        == 1
    )
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (run_id,)) == 1


def test_rs02_no_goal_is_a_409_and_nothing_starts(world: World) -> None:
    fde, pid, token = _setup(world, "Rs02", goal=None)
    fake = FakePipelineTemporal()
    world.gated_app.state.temporal = fake
    with joined(world):
        assert _rescore(world, token, pid, key("op-rs02")).status_code == 409
    assert not fake.starts


def test_rs03_a_refused_start_is_a_503_and_leaves_only_the_audit(world: World) -> None:
    fde, pid, token = _setup(world, "Rs03")
    fake = FakePipelineTemporal()
    fake.reject = True
    world.gated_app.state.temporal = fake
    with joined(world):
        assert _rescore(world, token, pid, key("op-rs03")).status_code == 503
        fake.reject = False
        assert (
            _rescore(world, token, pid, key("op-rs03b")).status_code == 202
        )  # press again (a new key)
