# ruff: noqa: F811, F401, E501
"""ISATVON breakdown edits on the joined command (real PostgreSQL): Macro Skill edit, Sub-Skill reorder, Sub-Skill delete.

Each is a single-commit writer run by `isatvon/joined.py::_run` (FDE role): the business rows, the ISATVON_EDIT /
ISATVON_DELETE audit, the `<COMMAND>_COMMAND` audit, the lease and the journal commit together. A refused business
step (stale / missing ETag, last Sub-Skill, Workflow BUILDING) answers its precise error and commits only the security
journal. The same key replayed writes nothing a second time."""

import json
import uuid
from typing import Any

from joined_pg_harness import World, _gated, assert_command_evidence, joined, key, scalar, world
from sbam_contracts.canonical import sha256_of
from test_isatvon_generate_joined_postgres import _seed as _seed_base
from test_isatvon_validate_api import MACRO, sample

SHA = sha256_of(sample()).removeprefix(
    "sha256:"
)  # the seeded Sub-Skills' content_sha256 = their ETag


def _seed(world: World, name: str, **kw: Any):  # type: ignore[no-untyped-def]
    """The shared seed, with a real ISATVON 1.4 Sub-Skill and a valid macro_category (the edit routes answer the whole row)."""
    fde, pid, token, wf, subs = _seed_base(world, name, **kw)
    with world.root() as root:
        root.execute(
            "UPDATE sbam.macro_skills SET macro_category=%s WHERE workflow_id=%s", (MACRO, str(wf))
        )
        for sub in subs:
            root.execute(
                "UPDATE sbam.sub_skills SET isatvon=%s::jsonb, content_sha256=%s WHERE id=%s",
                (json.dumps(sample()), SHA, sub),
            )
    return fde, pid, token, wf, subs


def _macro(world: World, wf: uuid.UUID) -> str:
    return str(scalar(world, "SELECT id FROM sbam.macro_skills WHERE workflow_id=%s", (str(wf),)))


def _patch_macro(world: World, token: str, pid: str, wf: uuid.UUID, macro: str, body: dict[str, Any], k: str, if_match: str | None):  # type: ignore[no-untyped-def]
    headers = {"Idempotency-Key": k}
    if if_match is not None:
        headers["If-Match"] = if_match
    return _gated(
        world,
        "PATCH",
        f"/projects/{pid}/workflows/{wf}/macro-skills/{macro}",
        token,
        json=body,
        headers=headers,
    )


def _patch_sub(world: World, token: str, pid: str, wf: uuid.UUID, sub: uuid.UUID, body: dict[str, Any], k: str, if_match: str | None):  # type: ignore[no-untyped-def]
    headers = {"Idempotency-Key": k}
    if if_match is not None:
        headers["If-Match"] = if_match
    return _gated(
        world,
        "PATCH",
        f"/projects/{pid}/workflows/{wf}/sub-skills/{sub}",
        token,
        json=body,
        headers=headers,
    )


def _delete_sub(world: World, token: str, pid: str, wf: uuid.UUID, sub: uuid.UUID, k: str, if_match: str | None = None):  # type: ignore[no-untyped-def]
    headers = {"Idempotency-Key": k}
    if if_match is not None:
        headers["If-Match"] = if_match
    return _gated(
        world, "DELETE", f"/projects/{pid}/workflows/{wf}/sub-skills/{sub}", token, headers=headers
    )


def _audits(world: World, action: str, entity: str) -> int:
    return int(
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND entity_id=%s",
            (action, entity),
        )
    )


def test_ed01_macro_edit_commits_row_audit_lease_and_journal_together(world: World) -> None:
    _fde, pid, token, wf, _subs = _seed(world, "Ed01")
    macro = _macro(world, wf)
    with joined(world):
        k = key("op-ed01")
        res = _patch_macro(world, token, pid, wf, macro, {"name": "Renamed"}, k, '"1"')
        assert res.status_code == 200, res.text
    assert scalar(world, "SELECT name FROM sbam.macro_skills WHERE id=%s", (macro,)) == "Renamed"
    assert _audits(world, "ISATVON_EDIT", macro) == 1
    assert_command_evidence(world, "isatvon_macro_skill_edit", k)


def test_ed02_stale_macro_etag_is_412_and_commits_only_the_journal(world: World) -> None:
    _fde, pid, token, wf, _subs = _seed(world, "Ed02")
    macro = _macro(world, wf)
    with joined(world):
        k = key("op-ed02")
        res = _patch_macro(world, token, pid, wf, macro, {"name": "Nope"}, k, '"99"')
        assert res.status_code == 412, res.text
    assert scalar(world, "SELECT name FROM sbam.macro_skills WHERE id=%s", (macro,)) == "M"
    assert _audits(world, "ISATVON_EDIT", macro) == 0
    assert_command_evidence(world, "isatvon_macro_skill_edit", k)


def test_ed03_same_key_replayed_writes_nothing_a_second_time(world: World) -> None:
    _fde, pid, token, wf, _subs = _seed(world, "Ed03")
    macro = _macro(world, wf)
    with joined(world):
        k = key("op-ed03")
        assert (
            _patch_macro(world, token, pid, wf, macro, {"name": "Once"}, k, '"1"').status_code
            == 200
        )
        again = _patch_macro(world, token, pid, wf, macro, {"name": "Once"}, k, '"1"')
        assert again.status_code == 409, again.text
    assert _audits(world, "ISATVON_EDIT", macro) == 1


def test_ed04_sub_skill_reorder_renumbers_siblings_atomically(world: World) -> None:
    _fde, pid, token, wf, subs = _seed(world, "Ed04")
    with joined(world):
        k = key("op-ed04")
        res = _patch_sub(world, token, pid, wf, subs[0], {"order": 2}, k, f'"{SHA}"')
        assert res.status_code == 200, res.text
    orders = [scalar(world, 'SELECT "order" FROM sbam.sub_skills WHERE id=%s', (s,)) for s in subs]
    assert orders == [2, 1]
    assert_command_evidence(world, "isatvon_sub_skill_edit", k)


def test_ed05_missing_if_match_is_428_and_commits_only_the_journal(world: World) -> None:
    _fde, pid, token, wf, subs = _seed(world, "Ed05")
    with joined(world):
        k = key("op-ed05")
        res = _patch_sub(world, token, pid, wf, subs[0], {"order": 2}, k, None)
        assert res.status_code == 428, res.text
    orders = [scalar(world, 'SELECT "order" FROM sbam.sub_skills WHERE id=%s', (s,)) for s in subs]
    assert orders == [1, 2]
    assert_command_evidence(world, "isatvon_sub_skill_edit", k)


def test_ed06_delete_sub_skill_soft_deletes_audits_and_renumbers_together(world: World) -> None:
    _fde, pid, token, wf, subs = _seed(world, "Ed06")
    with joined(world):
        k = key("op-ed06")
        res = _delete_sub(world, token, pid, wf, subs[0], k, f'"{SHA}"')
        assert res.status_code == 204, res.text
    assert (
        scalar(world, "SELECT deleted_at IS NOT NULL FROM sbam.sub_skills WHERE id=%s", (subs[0],))
        is True
    )
    assert scalar(world, 'SELECT "order" FROM sbam.sub_skills WHERE id=%s', (subs[1],)) == 1
    assert _audits(world, "ISATVON_DELETE", str(subs[0])) == 1
    assert_command_evidence(world, "isatvon_sub_skill_delete", k)


def test_ed07_deleting_the_last_sub_skill_is_409_and_commits_only_the_journal(world: World) -> None:
    _fde, pid, token, wf, subs = _seed(world, "Ed07", sub_states=("VALID",))
    with joined(world):
        k = key("op-ed07")
        res = _delete_sub(world, token, pid, wf, subs[0], k)
        assert res.status_code == 409, res.text
        assert res.json()["code"] == "MACRO_REQUIRES_SUB_SKILL"
    assert (
        scalar(world, "SELECT deleted_at IS NULL FROM sbam.sub_skills WHERE id=%s", (subs[0],))
        is True
    )
    assert _audits(world, "ISATVON_DELETE", str(subs[0])) == 0
    assert_command_evidence(world, "isatvon_sub_skill_delete", k)


def test_ed08_a_building_workflow_refuses_the_edit_and_commits_only_the_journal(
    world: World,
) -> None:
    _fde, pid, token, wf, _subs = _seed(world, "Ed08", wf_state="BUILDING")
    macro = _macro(world, wf)
    with joined(world):
        k = key("op-ed08")
        res = _patch_macro(world, token, pid, wf, macro, {"name": "Late"}, k, '"1"')
        assert res.status_code == 409, res.text
        assert res.json()["code"] == "WORKFLOW_BUILDING"
    assert scalar(world, "SELECT name FROM sbam.macro_skills WHERE id=%s", (macro,)) == "M"
    assert_command_evidence(world, "isatvon_macro_skill_edit", k)
