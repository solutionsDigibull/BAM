# ruff: noqa: F811, E501, S608
"""Batch 4: the masters writers (template lists, rule settings, master entries and versions, retire,
rule approve / reject / merge, duplicate dismiss) through the JOINED customer command, on real
restricted COMMAND logins (ADMIN role, tenant-context lease).

Default OFF stays the guarded path. Lost races are precise 409s raised inside the command from a
savepoint (never a 503); the business audit rows carry the command's operation id. Entry commands
re-read their DTO through the route's READ session after the commit.
Reuses the routing-ON `world` fixture (needs the owned qualification DSN, like the j-tests)."""

import threading
import time
import uuid
from typing import Any

import pytest
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.masters import lists, rule_settings, service
from sbam_contracts.masters import MasterType
from sbam_contracts.masters_api import MasterEntryCreate
from sbam_contracts.masters_v03 import MasterList
from sbam_contracts.rules_workspace import SETTING_DEFAULTS, RuleSettingKey
from test_db_routing_on_postgres import (  # noqa: F401  (fixtures + helpers)
    TENANT_A,
    World,
    _gated,
    world,
)
from test_joined_route_postgres import _runtime, _token, _user
from test_token_budget_joined_postgres import _wait_for_lock_waiter

EMPLOYEES = {"headers": ["Employee", "Job title"], "rows": [["Asha", "Buyer"], ["Ravi", "QA"]]}
EMPLOYEES_B = {"headers": ["Employee", "Job title"], "rows": [["Asha", "Lead"]]}


def _rule(rule_id: str, status: str = "Proposed", **extra: str) -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "rule_type_description": "Rule / Type: Quote / Validation; Description: every line has a price",
        "owner_version": "Owner: DigiBull; Version: draft-1",
        "record_status": status,
        "skill_ref": "SK-01; SK-3.1",
        "review_date": "2026-01-01",
        **extra,
    }


def _setting_doc(key: RuleSettingKey) -> dict[str, Any]:
    out: dict[str, Any] = SETTING_DEFAULTS[key].model_dump(mode="json")
    return out


def _audit(world: World, action: str, correlation: str) -> int:
    with world.root() as root:
        row = root.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND correlation_id=%s",
            (action, correlation),
        )
        result = row.fetchone()
        assert result is not None and isinstance(result[0], int)
        return result[0]


def _enroll(world: World, sid: str) -> str:
    token = _token(world, sid)
    assert _gated(world, "GET", "/admin/projects", token).status_code == 200
    return token


def _call(
    world: World,
    token: str,
    method: str,
    path: str,
    *,
    json: Any = None,
    key: str | None = None,
    if_match: str | None = None,
) -> Any:
    headers: dict[str, str] = {}
    if key is not None:
        headers["Idempotency-Key"] = key
    if if_match is not None:
        headers["If-Match"] = if_match
    return _gated(world, method, path, token, json=json, headers=headers)


@pytest.fixture
def joined(world: World) -> Any:
    time.sleep(1.2)  # a previous test's logout-all advanced the authentication horizon
    app = world.gated_app
    app.state.joined_commands = _runtime(world)
    yield world
    app.state.joined_commands = None


def _clear(world: World, table: str) -> None:
    with world.root() as root:
        root.execute(f"DELETE FROM sbam.{table} WHERE tenant_id=%s", (TENANT_A,))


def _create_rule(world: World, token: str, rule_id: str, key: str, status: str = "Proposed") -> Any:
    res = _call(
        world,
        token,
        "POST",
        "/admin/masters/RULES",
        json={"payload": _rule(rule_id, status)},
        key=key,
    )
    assert res.status_code == 201, res.text
    return res.json()


def _etag(world: World, token: str, path: str) -> str:
    res = _gated(world, "GET", path, token)
    assert res.status_code == 200, res.text
    return str(res.headers["etag"])


# ---- A1 / A2: template lists and rule settings (singleton PUTs) -----------------------------


SINGLETONS = [
    pytest.param(
        "/admin/master-lists/employees",
        "master_lists",
        EMPLOYEES,
        EMPLOYEES_B,
        "MASTER_LIST_REPLACED",
        "MASTER_LIST_PUT_COMMAND",
        id="list",
    ),
    pytest.param(
        "/admin/rule-settings/rbac_matrix",
        "rule_settings",
        _setting_doc(RuleSettingKey.RBAC_MATRIX),
        None,
        "RULE_SETTINGS_SAVED",
        "RULE_SETTING_PUT_COMMAND",
        id="setting",
    ),
]


def _second_doc(path: str, a: Any, b: Any) -> Any:
    if b is not None:
        return b
    doc = _setting_doc(RuleSettingKey.RBAC_MATRIX)
    doc["cells"][0][0] = "yes" if doc["cells"][0][0] == "no" else "no"  # one cell changed
    return doc


@pytest.mark.parametrize(("path", "table", "a", "b", "action", "command"), SINGLETONS)
def test_m01_default_off_then_joined_put_commits_business_audit_and_command_together(
    world: World, path: str, table: str, a: Any, b: Any, action: str, command: str
) -> None:
    time.sleep(1.2)
    _clear(world, table)
    app = world.gated_app
    app.state.joined_commands = None
    try:
        token = _enroll(world, "m01-" + table)
        off = _call(world, token, "PUT", path, json=a, if_match='"0"')
        assert off.status_code == 200, off.text  # runtime absent: current guarded path
        assert off.headers["etag"] == '"1"'
        app.state.joined_commands = _runtime(world)
        key = "key-m01-" + table
        second = _second_doc(path, a, b)
        ok = _call(world, token, "PUT", path, json=second, key=key, if_match='"1"')
        assert ok.status_code == 200, ok.text
        assert ok.headers["etag"] == '"2"'
        assert _audit(world, action, key) == 1  # business audit shares the operation id
        assert _audit(world, command, key) == 1  # and the command's own audit row
        assert (
            _call(world, token, "PUT", path, json=second, key=key, if_match='"1"').status_code
            == 409
        )
        assert _audit(world, action, key) == 1  # replay: nothing repeated
        no_etag = _call(world, token, "PUT", path, json=second, key=key + "-b")
        assert no_etag.status_code == 428
        stale = _call(world, token, "PUT", path, json=second, key=key + "-c", if_match='"9"')
        assert stale.status_code == 409  # precise VERSION_CONFLICT, not a 503
    finally:
        app.state.joined_commands = None
        _clear(world, table)


@pytest.mark.parametrize(("path", "table", "a", "b", "action", "command"), SINGLETONS)
def test_m02_first_save_race_loser_is_a_precise_409_never_a_503(
    joined: World, path: str, table: str, a: Any, b: Any, action: str, command: str
) -> None:
    """A (a joined command) inserts the first row and is held before COMMIT; B (HTTP, joined) blocks
    behind its unique entry. When A commits, B's insert fails: the savepoint maps it to 409."""
    world = joined
    _clear(world, table)
    token_b = _enroll(world, "m02b-" + table)
    _enroll(world, "m02a-" + table)
    user_a = _user("m02a-" + table)
    loser: dict[str, Any] = {}
    key_b = "key-m02-b-" + table
    second = _second_doc(path, a, b)
    thread = threading.Thread(
        target=lambda: loser.__setitem__(
            "res", _call(world, token_b, "PUT", path, json=second, key=key_b, if_match='"0"')
        )
    )

    def business(session: Any) -> Any:
        with operation_correlation("op-m02-a-" + table):
            out: Any
            if table == "master_lists":
                out = lists.apply_put_list(
                    session, user_a, "employees", MasterList.model_validate(a), '"0"', True
                )
            else:
                out = rule_settings.apply_put_setting(
                    session, user_a, "rbac_matrix", a, '"0"', True
                )
        thread.start()
        _wait_for_lock_waiter(world)
        assert "res" not in loser
        return out

    got = run_joined(
        _runtime(world),
        user_a,
        business,
        command="master_list_put" if table == "master_lists" else "rule_setting_put",
        payload=[path, "m02"],
        key="op-m02-a-" + table,
    )
    thread.join(60)
    assert got[1] == 1  # A (the winner) committed
    res = loser["res"]
    assert res.status_code == 409, res.text  # B: precise version conflict, not a 503
    assert _audit(world, action, key_b) == 0  # the loser's business wrote nothing
    assert _audit(world, command, key_b) == 1  # but its journal committed
    _clear(world, table)


# ---- A5 / A4 / A3: entries, versions, retire -------------------------------------------------


def test_m03_entry_create_version_retire_through_the_joined_command(joined: World) -> None:
    world = joined
    token = _enroll(world, "m03")
    key = "key-m03-create"
    made = _call(
        world,
        token,
        "POST",
        "/admin/masters/RULES",
        json={"payload": _rule("RULE-ALPHA-01")},
        key=key,
    )
    assert made.status_code == 201, made.text
    entry_id = made.json()["id"]
    assert made.json()["stable_id"] == "RULE-ALPHA-01" and made.headers["etag"] == '"1"'
    assert _audit(world, "MASTER_ENTRY_CREATED", key) == 1  # business audit shares the operation id
    assert _audit(world, "MASTER_ENTRY_CREATE_COMMAND", key) == 1
    again = _call(
        world,
        token,
        "POST",
        "/admin/masters/RULES",
        json={"payload": _rule("RULE-ALPHA-01")},
        key="key-m03-dup",
    )
    assert (
        again.status_code == 409 and "already has an entry" in again.json()["title"]
    )  # savepoint 409
    replay = _call(
        world,
        token,
        "POST",
        "/admin/masters/RULES",
        json={"payload": _rule("RULE-ALPHA-01")},
        key=key,
    )
    assert replay.status_code == 409  # replay: nothing repeated
    assert _audit(world, "MASTER_ENTRY_CREATED", key) == 1
    path = f"/admin/masters/RULES/{entry_id}"
    tag = _etag(world, token, path)
    vkey = "key-m03-version"
    version = _call(
        world,
        token,
        "POST",
        path + "/versions",
        json={"payload": _rule("RULE-ALPHA-01", owner_version="Owner: DigiBull; Version: draft-2")},
        key=vkey,
        if_match=tag,
    )
    assert version.status_code == 201, version.text
    assert version.json()["version"] == 2 and version.headers["etag"] == '"2"'
    assert _audit(world, "MASTER_VERSION_CREATED", vkey) == 1
    no_etag = _call(
        world,
        token,
        "POST",
        path + "/versions",
        json={"payload": _rule("RULE-ALPHA-01")},
        key="key-m03-428",
    )
    assert no_etag.status_code == 428
    stale = _call(
        world,
        token,
        "POST",
        path + "/versions",
        json={"payload": _rule("RULE-ALPHA-01")},
        key="key-m03-409",
        if_match=tag,
    )
    assert stale.status_code == 409  # the entry moved on: precise VERSION_CONFLICT
    tag2 = _etag(world, token, path)
    rkey = "key-m03-retire"
    retired = _call(world, token, "POST", path + "/retire", key=rkey, if_match=tag2)
    assert retired.status_code == 200 and retired.json()["status"] == "RETIRED"
    assert _audit(world, "MASTER_ENTRY_RETIRED", rkey) == 1
    tag3 = _etag(world, token, path)
    again_r = _call(world, token, "POST", path + "/retire", key="key-m03-retire-2", if_match=tag3)
    assert again_r.status_code == 200 and again_r.json()["status"] == "RETIRED"
    assert _audit(world, "MASTER_ENTRY_RETIRED", "key-m03-retire-2") == 0  # idempotent: no write


def test_m04_entry_create_in_a_project_locks_it_and_refuses_an_archived_one(joined: World) -> None:
    world = joined
    token = _enroll(world, "m04")
    made = _call(world, token, "POST", "/admin/projects", json={"name": "M04 P"}, key="key-m04-p")
    assert made.status_code == 201, made.text
    pid = made.json()["id"]
    ok = _call(
        world,
        token,
        "POST",
        "/admin/masters/RULES",
        json={"payload": _rule("RULE-BRAVO-01"), "project_id": pid},
        key="key-m04-ok",
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["project_id"] == pid
    with world.root() as root:
        root.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (pid,))
    refused = _call(
        world,
        token,
        "POST",
        "/admin/masters/RULES",
        json={"payload": _rule("RULE-BRAVO-02"), "project_id": pid},
        key="key-m04-archived",
    )
    assert refused.status_code == 409 and refused.json()["code"] == "PROJECT_ARCHIVED"
    unknown = _call(
        world,
        token,
        "POST",
        "/admin/masters/RULES",
        json={"payload": _rule("RULE-BRAVO-03"), "project_id": str(uuid.uuid4())},
        key="key-m04-unknown",
    )
    assert unknown.status_code == 404


def test_m05_stable_id_race_loser_is_a_precise_409_never_a_503(joined: World) -> None:
    """A creates RULE-CHARLIE-01 and is held before COMMIT; B (HTTP) creates the same stable id and
    blocks on the partial unique index; after A commits, B gets the savepoint 409."""
    world = joined
    token_b = _enroll(world, "m05b")
    _enroll(world, "m05a")
    user_a = _user("m05a")
    loser: dict[str, Any] = {}
    thread = threading.Thread(
        target=lambda: loser.__setitem__(
            "res",
            _call(
                world,
                token_b,
                "POST",
                "/admin/masters/RULES",
                json={"payload": _rule("RULE-CHARLIE-01")},
                key="key-m05-b",
            ),
        )
    )

    def business(session: Any) -> Any:
        with operation_correlation("op-m05-a"):
            out = service.apply_create_entry(
                session,
                user_a,
                MasterType.RULES,
                MasterEntryCreate(payload=_rule("RULE-CHARLIE-01")),
                in_command=True,
            )
        thread.start()
        _wait_for_lock_waiter(world)
        assert "res" not in loser
        return out[0].id

    got = run_joined(
        _runtime(world),
        user_a,
        business,
        command="master_entry_create",
        payload=["m05"],
        key="op-m05-a",
    )
    thread.join(60)
    assert got is not None  # A committed
    res = loser["res"]
    assert res.status_code == 409 and "already has an entry" in res.json()["title"], res.text
    assert _audit(world, "MASTER_ENTRY_CREATED", "key-m05-b") == 0
    assert _audit(world, "MASTER_ENTRY_CREATE_COMMAND", "key-m05-b") == 1


# ---- A6 / A7: rule lifecycle and duplicate dismiss -------------------------------------------


def test_m06_rule_approve_reject_merge_and_dismiss(joined: World) -> None:
    world = joined
    token = _enroll(world, "m06")
    a = _create_rule(world, token, "RULE-DELTA-01", "key-m06-a")
    b = _create_rule(world, token, "RULE-DELTA-02", "key-m06-b")
    c = _create_rule(world, token, "RULE-DELTA-03", "key-m06-c")
    d = _create_rule(world, token, "RULE-DELTA-04", "key-m06-d")
    path = "/admin/rules/{}/{}"
    tag_a = _etag(world, token, f"/admin/masters/RULES/{a['id']}")
    approve = _call(
        world, token, "POST", path.format(a["id"], "approve"), key="key-m06-approve", if_match=tag_a
    )
    assert approve.status_code == 200, approve.text
    assert approve.json()["version"] == 2
    assert _audit(world, "RULE_APPROVED", "key-m06-approve") == 1
    assert _audit(world, "RULE_APPROVE_COMMAND", "key-m06-approve") == 1
    tag_a2 = _etag(world, token, f"/admin/masters/RULES/{a['id']}")
    again = _call(
        world, token, "POST", path.format(a["id"], "approve"), key="key-m06-again", if_match=tag_a2
    )
    assert again.status_code == 409 and again.json()["code"] == "INVALID_TRANSITION"  # precise
    tag_b = _etag(world, token, f"/admin/masters/RULES/{b['id']}")
    rejected = _call(
        world,
        token,
        "POST",
        path.format(b["id"], "reject"),
        json={"reason": "not needed"},
        key="key-m06-reject",
        if_match=tag_b,
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "RETIRED"
    assert _audit(world, "RULE_REJECTED", "key-m06-reject") == 1
    tag_c = _etag(world, token, f"/admin/masters/RULES/{c['id']}")
    merged = _call(
        world,
        token,
        "POST",
        path.format(c["id"], "merge"),
        json={"into": "RULE-DELTA-01"},
        key="key-m06-merge",
        if_match=tag_c,
    )
    assert merged.status_code == 200, merged.text
    assert merged.json()["status"] == "RETIRED"
    assert _audit(world, "RULE_MERGED", "key-m06-merge") == 1
    tag_d = _etag(world, token, f"/admin/masters/RULES/{d['id']}")
    bad_target = _call(
        world,
        token,
        "POST",
        path.format(d["id"], "merge"),
        json={"into": "RULE-DELTA-02"},  # retired: not a live rule
        key="key-m06-badmerge",
        if_match=tag_d,
    )
    assert bad_target.status_code == 422
    dismiss = _call(
        world,
        token,
        "POST",
        "/admin/rules/duplicates/dismiss",
        json={"a": "RULE-DELTA-01", "b": "RULE-DELTA-04"},
        key="key-m06-dismiss",
    )
    assert dismiss.status_code == 204
    assert _audit(world, "RULE_DUPLICATE_DISMISSED", "key-m06-dismiss") == 1
    assert _audit(world, "RULE_DUPLICATE_DISMISS_COMMAND", "key-m06-dismiss") == 1
    again_d = _call(
        world,
        token,
        "POST",
        "/admin/rules/duplicates/dismiss",
        json={"a": "RULE-DELTA-04", "b": "RULE-DELTA-01"},
        key="key-m06-dismiss-2",
    )
    assert again_d.status_code == 204
    assert _audit(world, "RULE_DUPLICATE_DISMISSED", "key-m06-dismiss-2") == 0  # idempotent
    unknown = _call(
        world,
        token,
        "POST",
        "/admin/rules/duplicates/dismiss",
        json={"a": "RULE-DELTA-01", "b": "RULE-NOPE-99"},
        key="key-m06-dismiss-3",
    )
    assert unknown.status_code == 404


# ---- revocation (one writer stands for the shared mechanism) -----------------------------------


def test_m07_revocation_first_denies_and_changes_nothing(joined: World) -> None:
    world = joined
    _clear(world, "master_lists")
    token = _enroll(world, "m07")
    path = "/admin/master-lists/employees"
    assert (
        _call(
            world, token, "PUT", path, json=EMPLOYEES, key="key-m07-0001", if_match='"0"'
        ).status_code
        == 200
    )
    assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
    key = "key-m07-0002"
    denied = _call(world, token, "PUT", path, json=EMPLOYEES_B, key=key, if_match='"1"')
    assert denied.status_code == 401
    assert _audit(world, "MASTER_LIST_REPLACED", key) == 0
    with world.root() as root:
        version = root.execute(
            "SELECT row_version FROM sbam.master_lists WHERE tenant_id=%s", (TENANT_A,)
        ).fetchone()
    assert version == (1,)  # the revoked command changed nothing
    _clear(world, "master_lists")


def test_m08_command_first_holds_authority_so_revocation_waits_then_wins_afterwards(
    joined: World,
) -> None:
    world = joined
    _clear(world, "master_lists")
    token = _enroll(world, "m08")
    user = _user("m08")
    done: dict[str, Any] = {}
    thread = threading.Thread(
        target=lambda: done.__setitem__(
            "status", _gated(world, "POST", "/auth/logout-all", token).status_code
        )
    )

    def business(session: Any) -> Any:
        thread.start()
        _wait_for_lock_waiter(world)
        assert "status" not in done  # revocation waiting, not yet committed
        with operation_correlation("op-m08-aaaa"):
            return lists.apply_put_list(
                session, user, "employees", MasterList.model_validate(EMPLOYEES), '"0"', True
            )

    run_joined(
        _runtime(world),
        user,
        business,
        command="master_list_put",
        payload=["m08"],
        key="op-m08-aaaa",
    )
    thread.join(60)
    with world.root() as root:
        version = root.execute(
            "SELECT row_version FROM sbam.master_lists WHERE tenant_id=%s", (TENANT_A,)
        ).fetchone()
    assert version == (1,)  # committed first
    assert done.get("status") == 204  # revocation completed only afterwards
    late = _call(
        world,
        token,
        "PUT",
        "/admin/master-lists/employees",
        json=EMPLOYEES_B,
        key="key-m08-late",
        if_match='"1"',
    )
    assert late.status_code == 401
    _clear(world, "master_lists")
