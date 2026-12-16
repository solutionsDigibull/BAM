# ruff: noqa: E501, RUF059
"""START template on real PostgreSQL: isatvon Macro / Sub-Skill `regenerate` on the joined command.

Commit (ISATVON_REGENERATE_STARTED audit with the server run id + lease + journal; the API moves no state) -> start
outside the lock under the deterministic id (conflict=FAIL) -> a rejected start is settled by START_FAILED so the sweep
never starts it behind the FDE's back -> a crash in the gap is re-driven by the sweep (bounded, then ABANDONED).
"""

import asyncio
import json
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
from sbam_workers import mirror
from test_isatvon_generate_joined_postgres import _seed
from test_pipeline_start_joined_postgres import FakeTemporal, _owner_sessions


def _macro(world: World, wf: uuid.UUID) -> str:
    return str(scalar(world, "SELECT id FROM sbam.macro_skills WHERE workflow_id=%s", (str(wf),)))


def _regen(
    world: World,
    token: str,
    pid: str,
    wf: uuid.UUID,
    kind: str,
    entity: str,
    k: str,
    body: dict[str, Any] | None = None,
) -> Any:
    return _gated(
        world,
        "POST",
        f"/projects/{pid}/workflows/{wf}/{kind}/{entity}/regenerate",
        token,
        json=body or {},
        headers={"Idempotency-Key": k},
    )


def _orphan(
    world: World,
    pid: str,
    wf: uuid.UUID,
    macro: str,
    fde: str,
    run_id: uuid.UUID,
    hint_chars: int = 0,
) -> None:
    after = {
        "run_id": str(run_id),
        "hint_chars": hint_chars,
        "sub_skill_id": None,
        "workflow_id": str(wf),
        "project_id": pid,
    }
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,after,correlation_id,at) "
            "VALUES(%s,(SELECT tenant_id FROM sbam.projects WHERE id=%s),%s,'ISATVON_REGENERATE_STARTED','macro_skill',%s,%s::jsonb,'seed',now() - interval '1 hour')",
            (uuid.uuid4(), pid, str(fde), macro, json.dumps(after)),
        )


def test_ir01_commit_first_then_start_with_the_committed_run_id(world: World) -> None:
    fde, pid, token, wf, subs = _seed(world, "Ir01")
    macro = _macro(world, wf)
    fake = FakeTemporal()
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-ir01")
        res = _regen(world, token, pid, wf, "macro-skills", macro, k)
        assert res.status_code == 202, res.text
    run_id = res.json()["run"]["id"]
    assert_command_evidence(world, "isatvon_regenerate", k)
    assert fake.started[f"isatvon-regen-{macro}"].run_id == uuid.UUID(run_id)
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (run_id,)) == 1
    assert scalar(
        world,
        "SELECT after->>'workflow_id' FROM sbam.audit_log WHERE action='ISATVON_REGENERATE_STARTED' AND after->>'run_id'=%s",
        (run_id,),
    ) == str(wf)
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='ISATVON_REGENERATE_START_FAILED' AND after->>'run_id'=%s",
            (run_id,),
        )
        == 0
    )


def test_ir02_sub_skill_route_and_idempotent_replay(world: World) -> None:
    fde, pid, token, wf, subs = _seed(world, "Ir02")
    fake = FakeTemporal()
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-ir02")
        first = _regen(world, token, pid, wf, "sub-skills", str(subs[0]), k)
        assert first.status_code == 202, first.text
        again = _regen(world, token, pid, wf, "sub-skills", str(subs[0]), k)
        assert again.status_code == 202 and again.json()["run"]["id"] == first.json()["run"]["id"]
    assert len(fake.started) == 1


def test_ir03_rejected_start_is_settled_and_never_started_later(world: World) -> None:
    fde, pid, token, wf, subs = _seed(world, "Ir03")
    macro = _macro(world, wf)
    world.gated_app.state.temporal = FakeTemporal(reject=True)
    with joined(world):
        assert (
            _regen(world, token, pid, wf, "macro-skills", macro, key("op-ir03")).status_code == 503
        )
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='ISATVON_REGENERATE_START_FAILED'  AND entity_id=%s",
            (macro,),
        )
        == 1
    )
    mirror.configure(_owner_sessions(world))
    healthy = FakeTemporal()
    assert (
        asyncio.run(
            mirror.start_orphan_isatvon_regenerates(
                as_temporal_client(healthy), older_than=timedelta(0)
            )
        )
        == 0
    )
    assert (
        f"isatvon-regen-{macro}" not in healthy.started
    )  # the FDE was told it failed: never started behind their back
    world.gated_app.state.temporal = healthy
    with joined(world):
        assert (
            _regen(world, token, pid, wf, "macro-skills", macro, key("op-ir03b")).status_code == 202
        )


def test_ir04_already_running_is_a_409_and_settled(world: World) -> None:
    fde, pid, token, wf, subs = _seed(world, "Ir04")
    macro = _macro(world, wf)
    fake = FakeTemporal()
    world.gated_app.state.temporal = fake
    with joined(world):
        assert (
            _regen(world, token, pid, wf, "macro-skills", macro, key("op-ir04")).status_code == 202
        )
        assert (
            _regen(world, token, pid, wf, "macro-skills", macro, key("op-ir04b")).status_code == 409
        )
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='ISATVON_REGENERATE_START_FAILED' AND entity_id=%s",
            (macro,),
        )
        == 1
    )


def test_ir05_committed_but_unstarted_is_swept_then_bounded(world: World) -> None:
    fde, pid, token, wf, subs = _seed(world, "Ir05")
    macro = _macro(world, wf)
    run_id = uuid.uuid4()
    _orphan(world, pid, wf, macro, fde, run_id)
    mirror.configure(_owner_sessions(world))
    fake = FakeTemporal()
    assert (
        asyncio.run(
            mirror.start_orphan_isatvon_regenerates(
                as_temporal_client(fake), older_than=timedelta(0)
            )
        )
        >= 1
    )
    assert fake.started[f"isatvon-regen-{macro}"].run_id == run_id
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (str(run_id),)) == 1
    # permanently rejecting: bounded, then ABANDONED (nothing to compensate)
    fde2, pid2, token2, wf2, subs2 = _seed(world, "Ir05b")
    macro2 = _macro(world, wf2)
    run2 = uuid.uuid4()
    _orphan(world, pid2, wf2, macro2, fde2, run2)
    rejecting = FakeTemporal(reject=True)
    for _ in range(mirror.MAX_START_ATTEMPTS + 2):
        asyncio.run(
            mirror.start_orphan_isatvon_regenerates(
                as_temporal_client(rejecting), older_than=timedelta(0)
            )
        )
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='ISATVON_REGENERATE_ABANDONED' AND after->>'run_id'=%s",
            (str(run2),),
        )
        == 1
    )


def test_ir06_a_request_with_a_hint_is_abandoned_not_started_without_it(world: World) -> None:
    fde, pid, token, wf, subs = _seed(world, "Ir06")
    macro = _macro(world, wf)
    run_id = uuid.uuid4()
    _orphan(world, pid, wf, macro, fde, run_id, hint_chars=12)
    mirror.configure(_owner_sessions(world))
    fake = FakeTemporal()
    asyncio.run(
        mirror.start_orphan_isatvon_regenerates(as_temporal_client(fake), older_than=timedelta(0))
    )
    assert not fake.started
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='ISATVON_REGENERATE_ABANDONED' AND after->>'run_id'=%s",
            (str(run_id),),
        )
        == 1
    )
