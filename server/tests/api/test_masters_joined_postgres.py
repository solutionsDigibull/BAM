# ruff: noqa: E501
"""Joined-command acceptance for the masters writers batch: samples load (and, by the same runner, bulk upsert and
document reroute). Real PostgreSQL, restricted COMMAND logins, real central authority."""

import time

from joined_pg_harness import (
    World,
    _gated,
    _token,
    assert_command_evidence,
    assert_no_command_evidence,
    joined,
    key,
    scalar,
    world,
)


def _admin(world: World, sid: str) -> str:
    token = _token(world, sid)
    assert _gated(world, "GET", "/admin/projects", token).status_code == 200  # enroll
    return token


def _rows(world: World) -> int:
    return int(scalar(world, "SELECT count(*) FROM sbam.master_entries") or 0)


def test_mst01_samples_load_commits_rows_audit_and_journal_then_replays(world: World) -> None:
    time.sleep(1.2)
    token = _admin(world, "mst01")
    before = _rows(world)
    with joined(world):
        k = key("op-mst01")
        res = _gated(world, "POST", "/admin/masters/samples", token, headers={"Idempotency-Key": k})
        assert res.status_code == 200, res.text
        assert _rows(world) > before
        assert_command_evidence(world, "master_samples_load", k)
        again = _gated(
            world, "POST", "/admin/masters/samples", token, headers={"Idempotency-Key": k}
        )
        assert again.status_code == 409, again.text  # the same operation id is never run twice
        rows = _rows(world)
        k2 = key("op-mst01b")
        second = _gated(
            world, "POST", "/admin/masters/samples", token, headers={"Idempotency-Key": k2}
        )
        assert second.status_code == 200, second.text
        assert _rows(world) == rows  # existing ids are skipped, never overwritten


def test_mst02_revoked_session_loads_nothing(world: World) -> None:
    time.sleep(1.2)
    token = _admin(world, "mst02")
    assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
    before = _rows(world)
    with joined(world):
        k = key("op-mst02")
        res = _gated(world, "POST", "/admin/masters/samples", token, headers={"Idempotency-Key": k})
        assert res.status_code == 401, res.text
    assert _rows(world) == before
    assert_no_command_evidence(world, "master_samples_load", k)


def _exports(world: World) -> int:
    return int(
        scalar(world, "SELECT count(*) FROM sbam.audit_log WHERE action='MASTERS_EXPORTED'") or 0
    )


def test_mst03_export_is_audited_in_the_command_and_a_revoked_session_gets_no_workbook(
    world: World,
) -> None:
    time.sleep(1.2)
    token = _admin(world, "mst03")
    before = _exports(world)
    with joined(world):
        res = _gated(world, "GET", "/admin/masters/export", token)
        assert res.status_code == 200, res.text
        assert res.content[:2] == b"PK"  # an xlsx
    assert _exports(world) == before + 1
    assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
    with joined(world):
        refused = _gated(world, "GET", "/admin/masters/export", token)
        assert refused.status_code == 401, refused.text
        assert b"PK" not in refused.content[:2]  # no workbook for a refused request
    assert _exports(world) == before + 1  # and no audit row for it
