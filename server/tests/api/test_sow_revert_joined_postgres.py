# ruff: noqa: F811, E501
"""SOW revert (drop the open draft, back to the approved version) on the joined command (real PostgreSQL).

One commit: the draft's SUPERSEDED transition, the project back to WORKFLOW_CREATED, the pointer move, the
SOW_REVERTED audit, the `SOW_REVERT_COMMAND` audit, the lease and the journal. Refusals (no draft, no approved
SOW) answer their precise 409 and commit only the journal; an unassigned or revoked caller writes nothing.
"""

import threading

from joined_pg_harness import (
    World,
    _gated,
    assert_command_evidence,
    assert_no_command_evidence,
    joined,
    key,
    revoke_all,
    scalar,
    world,  # noqa: F401
)
from test_sow_versions_joined_postgres import _new_version, _setup, _versions


def _revert(world: World, token: str, pid: str, k: str, reason: str = "back to approved"):  # type: ignore[no-untyped-def]
    return _gated(
        world, "POST", f"/projects/{pid}/sow/revert", token,
        json={"reason": reason}, headers={"Idempotency-Key": k},
    )  # fmt: skip


def _state(world: World, pid: str) -> str:
    return str(scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid,)))


def test_rv01_revert_commits_supersede_project_pointer_audit_lease_and_journal_together(
    world: World,
) -> None:
    _fde, pid, token, _ = _setup(world, "Rv01", approved=True)
    with joined(world):
        assert _new_version(world, token, pid, key("op-rv01n")).status_code == 201
        k = key("op-rv01")
        res = _revert(world, token, pid, k)
        assert res.status_code == 200, res.text
    assert res.json()["version"] == 1
    assert _versions(world, pid) == 2  # the draft stays in the history
    assert (
        scalar(
            world, "SELECT state FROM sbam.sow_versions WHERE project_id=%s AND version=2", (pid,)
        )
        == "SUPERSEDED"
    )
    assert _state(world, pid) == "WORKFLOW_CREATED"
    assert (
        scalar(
            world,
            "SELECT v.version FROM sbam.sows s JOIN sbam.sow_versions v ON v.id=s.current_version_id WHERE s.project_id=%s",
            (pid,),
        )
        == 1
    )
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SOW_REVERTED' AND correlation_id=%s",
            (k,),
        )
        == 1
    )
    assert_command_evidence(world, "sow_revert", k)
    replay = _revert(world, token, pid, k)  # the same key: refused, nothing written twice
    assert replay.status_code == 409, replay.text
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SOW_REVERTED' AND entity_id IS NOT NULL AND correlation_id=%s",
            (k,),
        )
        == 1
    )


def test_rv02_nothing_to_revert_is_a_precise_409_and_commits_only_the_journal(world: World) -> None:
    _fde, pid, token, _ = _setup(world, "Rv02", approved=True)  # approved is current: no open draft
    with joined(world):
        k = key("op-rv02")
        res = _revert(world, token, pid, k)
        assert res.status_code == 409, res.text
        assert res.json()["code"] == "NOT_IN_REVIEW"
    assert _state(world, pid) == "WORKFLOW_CREATED"
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SOW_REVERTED' AND correlation_id=%s",
            (k,),
        )
        == 0
    )
    assert_command_evidence(world, "sow_revert", k)


def test_rv03_unassigned_or_revoked_callers_write_nothing(world: World) -> None:
    _fde, pid, token, _ = _setup(world, "Rv03a", approved=True, assigned=False)
    with joined(world):
        k = key("op-rv03a")
        assert _revert(world, token, pid, k).status_code == 404
    assert _state(world, pid) == "WORKFLOW_CREATED"  # nothing moved
    assert_no_command_evidence(world, "sow_revert", k)

    _fde, pid, token, _ = _setup(world, "Rv03b", approved=True)
    with joined(world):
        assert _new_version(world, token, pid, key("op-rv03b")).status_code == 201
    revoke_all(world, token)
    with joined(world):
        k = key("op-rv03c")
        assert _revert(world, token, pid, k).status_code in {401, 404}
    assert _state(world, pid) == "SOW_REVIEW"  # the draft is still open
    assert_no_command_evidence(world, "sow_revert", k)


def test_rv04_parallel_reverts_supersede_once(world: World) -> None:
    _fde, pid, token, _ = _setup(world, "Rv04", approved=True)
    with joined(world):
        assert _new_version(world, token, pid, key("op-rv04n")).status_code == 201
        codes: list[int] = []

        def one(n: int) -> None:
            codes.append(_revert(world, token, pid, key(f"op-rv04{n}")).status_code)

        threads = [threading.Thread(target=one, args=(n,)) for n in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(90)
    assert sorted(codes) == [
        200,
        409,
    ], codes  # the sows row lock: the second finds nothing to revert
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='SOW_REVERTED' AND tenant_id IS NOT NULL AND entity_id=(SELECT approved_version_id::text FROM sbam.sows WHERE project_id=%s)",
            (pid,),
        )
        == 1
    )
