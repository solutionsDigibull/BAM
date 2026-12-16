# ruff: noqa: E501
"""Commit-first SOW regeneration resumed from SOW_GENERATION_FAILED on the joined command (real PostgreSQL)."""

import asyncio
import json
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


def _setup(world: World, name: str, state: str = "SOW_GENERATION_FAILED"):  # type: ignore[no-untyped-def]
    fde, pid = seed_fde_project(world, name)
    with world.root() as root:
        root.execute("UPDATE sbam.projects SET state=%s WHERE id=%s", (state, pid))
        root.execute(
            "INSERT INTO sbam.knowledge_versions(id,tenant_id,project_id,version,run_id,cognee_dataset,coverage,state,row_version) "
            "VALUES(%s,(SELECT tenant_id FROM sbam.projects WHERE id=%s),%s,1,%s,'ds','{}'::jsonb,'READY',1)",
            (uuid.uuid4(), pid, pid, uuid.uuid4()),
        )
    token = fde_token(world, fde, name.lower())
    enroll(world, token)
    return fde, pid, token


def _regen(world: World, token: str, pid: str, k: str):  # type: ignore[no-untyped-def]
    return _gated(
        world,
        "POST",
        f"/projects/{pid}/sow/regenerate",
        token,
        json={},
        headers={"Idempotency-Key": k},
    )


def test_sr01_resumed_regeneration_commits_first_then_starts_with_the_committed_run_id(
    world: World,
) -> None:
    _fde, pid, token = _setup(world, "Sr01")
    fake = FakeTemporal()
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-sr01")
        res = _regen(world, token, pid, k)
        assert res.status_code == 202, res.text
    run_id = res.json()["run"]["id"]
    assert scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid,)) == "SOW_GENERATING"
    assert_command_evidence(world, "sow_regenerate", k)
    assert fake.started[f"pipeline-{pid}"].run_id == uuid.UUID(run_id)
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (run_id,)) == 1


def test_sr02_rejected_start_returns_to_the_retryable_failed_state(world: World) -> None:
    _fde, pid, token = _setup(world, "Sr02")
    world.gated_app.state.temporal = FakeTemporal(reject=True)
    with joined(world):
        assert _regen(world, token, pid, key("op-sr02")).status_code == 503
    assert (
        scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid,))
        == "SOW_GENERATION_FAILED"
    )
    world.gated_app.state.temporal = FakeTemporal()
    time.sleep(0.1)
    with joined(world):
        assert _regen(world, token, pid, key("op-sr02b")).status_code == 202


def test_sr03_committed_but_unstarted_is_swept_then_bounded(world: World) -> None:
    fde, pid, _token = _setup(world, "Sr03", "SOW_GENERATING")
    run_id = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at) "
            "VALUES(%s,(SELECT tenant_id FROM sbam.projects WHERE id=%s),%s,'SOW_REGENERATE_STARTED','project',%s,%s::jsonb,'seed',now() - interval '1 hour')",
            (uuid.uuid4(), pid, str(fde), pid, f'{{"run_id": "{run_id}", "resumed": true}}'),
        )
    mirror.configure(_owner_sessions(world))
    fake = FakeTemporal()
    assert (
        asyncio.run(
            mirror.start_orphan_regenerates(as_temporal_client(fake), older_than=timedelta(0))
        )
        >= 1
    )
    assert fake.started[f"pipeline-{pid}"].run_id == run_id
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (run_id,)) == 1
    # permanently rejecting: bounded then compensated
    fde2, pid2, _ = _setup(world, "Sr03b", "SOW_GENERATING")
    run2 = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at) "
            "VALUES(%s,(SELECT tenant_id FROM sbam.projects WHERE id=%s),%s,'SOW_REGENERATE_STARTED','project',%s,%s::jsonb,'seed',now() - interval '1 hour')",
            (uuid.uuid4(), pid2, str(fde2), pid2, f'{{"run_id": "{run2}", "resumed": true}}'),
        )
    rejecting = FakeTemporal(reject=True)
    for _ in range(mirror.MAX_START_ATTEMPTS + 2):
        asyncio.run(
            mirror.start_orphan_regenerates(as_temporal_client(rejecting), older_than=timedelta(0))
        )
    assert (
        scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid2,))
        == "SOW_GENERATION_FAILED"
    )
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SOW_REGENERATE_ABANDONED' AND after->>'run_id'=%s",
            (str(run2),),
        )
        == 1
    )


def test_sr03c_a_resume_that_carried_answers_is_abandoned_never_restarted_without_them(
    world: World,
) -> None:
    """The sweep re-starts from the audit row, which holds only the answers' COUNT: starting without
    them would silently drop the FDE's words, so it abandons (SOW_GENERATION_FAILED + the
    SOW_REGENERATE_ABANDONED audit) and never starts the pipeline."""
    fde, pid, _ = _setup(world, "Sr03c", "SOW_GENERATING")
    run_id = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at) "
            "VALUES(%s,(SELECT tenant_id FROM sbam.projects WHERE id=%s),%s,'SOW_REGENERATE_STARTED','project',%s,%s::jsonb,'seed',now() - interval '1 hour')",
            (
                uuid.uuid4(),
                pid,
                str(fde),
                pid,
                json.dumps({"run_id": str(run_id), "resumed": True, "answers": 2}),
            ),
        )
    mirror.configure(_owner_sessions(world))
    fake = FakeTemporal()
    asyncio.run(mirror.start_orphan_regenerates(as_temporal_client(fake), older_than=timedelta(0)))
    assert fake.started == {}  # never started without the answers
    assert (
        scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid,))
        == "SOW_GENERATION_FAILED"
    )
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SOW_REGENERATE_ABANDONED' AND after->>'run_id'=%s",
            (str(run_id),),
        )
        == 1
    )
