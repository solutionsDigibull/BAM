# ruff: noqa: E501
"""Commit-first knowledge rebuild on the joined command (same template as the pipeline start) on real PostgreSQL."""

import asyncio
import time
import uuid
from datetime import timedelta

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
from sbam_workers import mirror
from test_pipeline_start_joined_postgres import FakeTemporal, _owner_sessions


def _setup(world: World, name: str):  # type: ignore[no-untyped-def]
    fde, pid = seed_fde_project(world, name)
    token = fde_token(world, fde, name.lower())
    enroll(world, token)
    return fde, pid, token


def _rebuild(world: World, token: str, pid: str, k: str):  # type: ignore[no-untyped-def]
    return _gated(
        world, "POST", f"/projects/{pid}/knowledge/rebuild", token, headers={"Idempotency-Key": k}
    )


def _versions(world: World, pid: str, state: str) -> int:
    return int(
        scalar(
            world,
            "SELECT count(*) FROM sbam.knowledge_versions WHERE project_id=%s AND state=%s",
            (pid, state),
        )
        or 0
    )


def test_kr01_commit_first_then_start_with_the_committed_run_id(world: World) -> None:
    _fde, pid, token = _setup(world, "Kr01")
    fake = FakeTemporal()
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-kr01")
        res = _rebuild(world, token, pid, k)
        assert res.status_code == 202, res.text
    run_id = res.json()["run"]["id"]
    assert_command_evidence(world, "knowledge_rebuild", k)
    assert _versions(world, pid, "BUILDING") == 1
    assert (
        scalar(world, "SELECT count(*) FROM sbam.knowledge_versions WHERE run_id=%s", (run_id,))
        == 1
    )  # the committed version carries the workflow's run id
    assert fake.started[f"knowledge-{pid}"].run_id == uuid.UUID(run_id)


def test_kr02_rejected_start_marks_the_version_failed_not_stuck_building(world: World) -> None:
    _fde, pid, token = _setup(world, "Kr02")
    world.gated_app.state.temporal = FakeTemporal(reject=True)
    with joined(world):
        assert _rebuild(world, token, pid, key("op-kr02")).status_code == 503
    assert _versions(world, pid, "BUILDING") == 0 and _versions(world, pid, "FAILED") == 1
    world.gated_app.state.temporal = FakeTemporal()
    time.sleep(0.1)
    with joined(world):
        assert (
            _rebuild(world, token, pid, key("op-kr02b")).status_code == 202
        )  # not blocked by a stuck BUILDING


def test_kr03_committed_but_unstarted_is_swept_then_bounded(world: World) -> None:
    fde, pid, _token = _setup(world, "Kr03")
    # simulate the crash: the version + audit are committed, the start never happened, no compensation ran
    run_id = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.knowledge_versions(id,tenant_id,project_id,version,run_id,cognee_dataset,coverage,state,row_version) "
            "VALUES(%s,(SELECT tenant_id FROM sbam.projects WHERE id=%s),%s,1,%s,'ds','{}'::jsonb,'BUILDING',1)",
            (uuid.uuid4(), pid, pid, run_id),
        )
        root.execute(
            "INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at) "
            "VALUES(%s,(SELECT tenant_id FROM sbam.projects WHERE id=%s),%s,'KNOWLEDGE_REBUILD_STARTED','project',%s,%s::jsonb,'seed',now() - interval '1 hour')",
            (uuid.uuid4(), pid, str(fde), pid, f'{{"run_id": "{run_id}"}}'),
        )
    mirror.configure(_owner_sessions(world))
    fake = FakeTemporal()
    assert (
        asyncio.run(mirror.start_orphan_rebuilds(as_temporal_client(fake), older_than=timedelta(0)))
        >= 1
    )
    assert fake.started[f"knowledge-{pid}"].run_id == run_id
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (run_id,)) == 1
    # a permanently rejecting Temporal: bounded, then the version is FAILED (compensated), audited once
    run2 = uuid.uuid4()
    fde2, pid2, _ = _setup(world, "Kr03b")
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.knowledge_versions(id,tenant_id,project_id,version,run_id,cognee_dataset,coverage,state,row_version) "
            "VALUES(%s,(SELECT tenant_id FROM sbam.projects WHERE id=%s),%s,1,%s,'ds','{}'::jsonb,'BUILDING',1)",
            (uuid.uuid4(), pid2, pid2, run2),
        )
        root.execute(
            "INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at) "
            "VALUES(%s,(SELECT tenant_id FROM sbam.projects WHERE id=%s),%s,'KNOWLEDGE_REBUILD_STARTED','project',%s,%s::jsonb,'seed',now() - interval '1 hour')",
            (uuid.uuid4(), pid2, str(fde2), pid2, f'{{"run_id": "{run2}"}}'),
        )
    rejecting = FakeTemporal(reject=True)
    for _ in range(mirror.MAX_START_ATTEMPTS + 2):
        asyncio.run(
            mirror.start_orphan_rebuilds(as_temporal_client(rejecting), older_than=timedelta(0))
        )
    assert _versions(world, pid2, "FAILED") == 1 and _versions(world, pid2, "BUILDING") == 0
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='KNOWLEDGE_REBUILD_ABANDONED' AND after->>'run_id'=%s",
            (str(run2),),
        )
        == 1
    )
