# ruff: noqa: F811, F401, E501, RUF059
"""Workflow Commit request on the joined command (real PostgreSQL). The eligibility evaluation has its own tests
(`checks`); here it is stubbed so the invariants under test are the command's: approval committed FIRST with the
request key, the start outside the lock, same-key completion without a second approval, a stale hash refused.
"""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from joined_pg_harness import World, _gated, assert_command_evidence, joined, key, scalar, world
from test_isatvon_generate_joined_postgres import _seed
from test_pipeline_start_joined_postgres import FakeTemporal

HASH = "a" * 64


@pytest.fixture(autouse=True)
def _evaluation(monkeypatch: pytest.MonkeyPatch) -> None:
    ev = SimpleNamespace(
        workflow=SimpleNamespace(version="1.0.0"), ready=True, lineage=frozenset({HASH}),
        approved=lambda h: h in {HASH}, reasons=lambda: [],
    )  # fmt: skip
    monkeypatch.setattr("sbam_api.workflow_commit.checks.evaluate", lambda *a, **k: ev)


def _commit(world: World, token: str, pid: str, wf: uuid.UUID, k: str, etag: str = f'"{HASH}"'):  # type: ignore[no-untyped-def]
    return _gated(
        world,
        "POST",
        f"/projects/{pid}/workflows/{wf}/commit",
        token,
        headers={"Idempotency-Key": k, "If-Match": etag},
    )


def _approvals(world: World, wf: uuid.UUID) -> int:
    return int(
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='WORKFLOW_COMMIT_REQUESTED' AND entity_id=%s",
            (str(wf),),
        )
    )


def test_wc01_approval_commits_first_then_the_workflow_starts(world: World) -> None:
    fde, pid, token, wf, subs = _seed(world, "Wc01", wf_state="FROZEN", sub_states=("FROZEN",))
    fake = FakeTemporal()
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-wc01")
        res = _commit(world, token, pid, wf, k)
        assert res.status_code == 202, res.text
    assert_command_evidence(world, "workflow_commit_request", k)
    from sbam_contracts.workflow_commit import workflow_commit_id

    assert _approvals(world, wf) == 1 and list(fake.started) == [workflow_commit_id(wf)]
    assert res.json()["manifest_hash"] == HASH


def test_wc02_a_lost_start_is_finished_by_pressing_commit_again_with_the_same_key(
    world: World,
) -> None:
    fde, pid, token, wf, subs = _seed(world, "Wc02", wf_state="FROZEN", sub_states=("FROZEN",))
    fake = FakeTemporal(reject=True)
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-wc02")
        assert _commit(world, token, pid, wf, k).status_code == 503
        assert _approvals(world, wf) == 1  # the approval stands (a durable decision)
        fake.reject = False
        again = _commit(
            world, token, pid, wf, k
        )  # SAME key: the command is skipped, only the start repeats
        assert again.status_code == 202, again.text
    assert _approvals(world, wf) == 1 and len(fake.started) == 1


def test_wc03_a_stale_hash_is_refused_and_nothing_is_approved(world: World) -> None:
    fde, pid, token, wf, subs = _seed(world, "Wc03", wf_state="FROZEN", sub_states=("FROZEN",))
    fake = FakeTemporal()
    world.gated_app.state.temporal = fake
    with joined(world):
        res = _commit(world, token, pid, wf, key("op-wc03"), etag='"' + "b" * 64 + '"')
        assert res.status_code == 409
    assert _approvals(world, wf) == 0 and not fake.started


def test_wc04_the_key_cannot_be_reused_for_another_hash(world: World) -> None:
    fde, pid, token, wf, subs = _seed(world, "Wc04", wf_state="FROZEN", sub_states=("FROZEN",))
    world.gated_app.state.temporal = FakeTemporal()
    with joined(world):
        k = key("op-wc04")
        assert _commit(world, token, pid, wf, k).status_code == 202
        assert _commit(world, token, pid, wf, k, etag='"' + "c" * 64 + '"').status_code == 422
