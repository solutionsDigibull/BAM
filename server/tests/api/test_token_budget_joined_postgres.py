# ruff: noqa: F811, E501
"""Batch 3: token caps (`PUT /admin/projects/{id}/token-caps`) and the raise-once rule
(`POST /admin/projects/{id}/token-budget/raise` Admin, `POST /projects/{id}/token-budget/raise` FDE)
through the JOINED customer command, on real restricted COMMAND logins.

Default OFF stays the guarded path. With `app.state.joined_commands` set: ADMIN role for the Admin
routes; FDE role (assignment + active project re-verified FOR SHARE in the transaction, no per-project
lease) for the FDE route. The row is locked FOR UPDATE so two raises of one build serialise; the
second-raise refusal is returned and raised AFTER the commit so its audit row persists.
Reuses the routing-ON `world` fixture (needs the owned qualification DSN, like the j-tests)."""

import json
import threading
import time
import uuid
from typing import Any

import pytest
from sbam_api.core.conventions import ApiError
from sbam_api.core.joined_command import run_joined
from sbam_api.identity.session_policy import SessionRole
from sbam_api.token_budget import joined as tb_joined
from sbam_api.token_budget import service
from sbam_contracts.budget import BudgetCaps, RaiseCap
from test_db_routing_on_postgres import (  # noqa: F401  (fixtures + helpers)
    TENANT_A,
    World,
    _gated,
    world,
)
from test_joined_route_postgres import _runtime, _token, _user
from test_workflows_joined_postgres import _enroll_fde, _fde_user, _new_fde

CAPS_A = {
    "sub_skill_tokens": 500,
    "workflow_tokens": 1000,
    "knowledge_tokens": 2000,
    "first_alert_pct": 50,
    "second_alert_pct": 80,
}
CAPS_B = {**CAPS_A, "workflow_tokens": 1200}


def _project(world: World, tag: str, *, assign: uuid.UUID | None = None) -> str:
    admin = _token(world, "tb-admin-" + tag)
    made = _gated(
        world,
        "POST",
        "/admin/projects",
        admin,
        json={"name": "TB " + tag},
        headers={"Idempotency-Key": "key-tb-p-" + tag},
    )
    assert made.status_code == 201, made.text
    pid = str(made.json()["id"])
    if assign is not None:
        ok = _gated(
            world,
            "PUT",
            f"/admin/projects/{pid}/members",
            admin,
            json={"user_ids": [str(assign)]},
            headers={"Idempotency-Key": "key-tb-m-" + tag},
        )
        assert ok.status_code == 200, ok.text
    return pid


def _calls(world: World, pid: str, build: str, tokens: int) -> None:
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.llm_calls(id,tenant_id,project_id,alias,model,prompt_id,prompt_version,"
            "prompt_sha256,tokens_in,tokens_out,cost_usd,latency_ms,attempt,status,trace_id,"
            "context_manifest,correlation_id,temporal_workflow_id,activity_id,activity_attempt,"
            "output,row_version) VALUES(%s,%s,%s,'sbam-codegen','m','p','1',%s,%s,0,0,1,1,"
            "'SUCCEEDED','t','{}'::jsonb,'c',%s,%s,1,%s::jsonb,1)",
            (
                uuid.uuid4(),
                TENANT_A,
                pid,
                "0" * 64,
                tokens,
                build,
                "a-" + uuid.uuid4().hex,
                json.dumps({"x": 1}),
            ),
        )


def _audit(world: World, action: str, correlation: str) -> int:
    with world.root() as root:
        row = root.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND correlation_id=%s",
            (action, correlation),
        )
        result = row.fetchone()
        assert result is not None and isinstance(result[0], int)
        return result[0]


def _caps_row(world: World, pid: str) -> tuple[Any, ...] | None:
    with world.root() as root:
        return root.execute(
            "SELECT workflow_tokens,row_version,raised_builds FROM sbam.project_token_caps "
            "WHERE tenant_id=%s AND project_id=%s",
            (TENANT_A, pid),
        ).fetchone()


def _put_caps(
    world: World, token: str, pid: str, body: Any, key: str | None, if_match: str | None
) -> Any:
    headers: dict[str, str] = {}
    if key is not None:
        headers["Idempotency-Key"] = key
    if if_match is not None:
        headers["If-Match"] = if_match
    return _gated(
        world, "PUT", f"/admin/projects/{pid}/token-caps", token, json=body, headers=headers
    )


def _raise(
    world: World,
    token: str,
    path: str,
    build: str,
    tokens: int,
    key: str | None,
    scope: str = "WORKFLOW",
) -> Any:
    headers = {} if key is None else {"Idempotency-Key": key}
    return _gated(
        world,
        "POST",
        path,
        token,
        json={"scope": scope, "build_id": build, "tokens": tokens},
        headers=headers,
    )


def _enroll_admin(world: World, sid: str) -> str:
    token = _token(world, sid)
    assert _gated(world, "GET", "/admin/projects", token).status_code == 200
    return token


@pytest.fixture
def joined(world: World) -> Any:
    time.sleep(1.2)  # a previous test's logout-all advanced the authentication horizon
    app = world.gated_app
    app.state.joined_commands = _runtime(world)
    yield world
    app.state.joined_commands = None


def test_t01_default_off_then_joined_put_caps_commits_business_audit_and_command_together(
    world: World,
) -> None:
    time.sleep(1.2)
    app = world.gated_app
    app.state.joined_commands = None
    try:
        pid = _project(world, "t01")
        token = _enroll_admin(world, "t01a")
        off = _put_caps(world, token, pid, CAPS_A, None, '"0"')
        assert off.status_code == 200, off.text  # runtime absent: current guarded path
        assert off.headers["etag"] == '"1"'
        app.state.joined_commands = _runtime(world)
        key = "key-t01-0001"
        ok = _put_caps(world, token, pid, CAPS_B, key, '"1"')
        assert ok.status_code == 200, ok.text
        assert ok.headers["etag"] == '"2"' and ok.json()["caps"]["workflow_tokens"] == 1200
        assert (
            _audit(world, "TOKEN_CAPS_CHANGED", key) == 1
        )  # business audit shares the operation id
        assert _audit(world, "TOKEN_CAPS_PUT_COMMAND", key) == 1  # and the command's own audit row
        assert _put_caps(world, token, pid, CAPS_B, key, '"1"').status_code == 409  # replay
        assert _audit(world, "TOKEN_CAPS_CHANGED", key) == 1
        assert _put_caps(world, token, pid, CAPS_A, "key-t01-0002", None).status_code == 428
        assert _put_caps(world, token, pid, CAPS_A, "key-t01-0003", '"9"').status_code == 412
        assert _caps_row(world, pid)[:2] == (1200, 2)  # type: ignore[index]  # refusals changed nothing
    finally:
        app.state.joined_commands = None


def test_t02_first_save_race_loser_is_a_precise_412_never_a_503(joined: World) -> None:
    """Writer A (a joined command) inserts the project's first caps row and is held before COMMIT;
    writer B (HTTP, joined) blocks on the unique index behind it. When A commits, B's insert fails:
    the savepoint maps it to 412 and B's command still journals."""
    world = joined
    pid = _project(world, "t02")
    token_b = _enroll_admin(world, "t02b")
    _enroll_admin(world, "t02a")
    user_a = _user("t02a")
    loser: dict[str, Any] = {}
    key_b = "key-t02-b"
    thread = threading.Thread(
        target=lambda: loser.__setitem__(
            "res", _put_caps(world, token_b, pid, CAPS_B, key_b, '"0"')
        )
    )

    def business(session: Any) -> Any:
        out = service.apply_put_caps(
            session,
            user_a,
            uuid.UUID(pid),
            BudgetCaps(**CAPS_A),
            '"0"',
            correlation_id="op-t02-a",
            in_command=True,
        )
        thread.start()
        _wait_for_lock_waiter(world)
        assert "res" not in loser
        return out

    got = run_joined(
        _runtime(world),
        user_a,
        business,
        command="token_caps_put",
        payload=[pid, CAPS_A, '"0"'],
        key="op-t02-a",
    )
    thread.join(60)
    assert got.row_version == 1  # A (the winner) committed
    res = loser["res"]
    assert res.status_code == 412, res.text  # B: precise precondition failure, not a 503
    assert _caps_row(world, pid)[:2] == (1000, 1)  # type: ignore[index]
    assert _audit(world, "TOKEN_CAPS_CHANGED", key_b) == 0  # the loser's business wrote nothing
    assert _audit(world, "TOKEN_CAPS_PUT_COMMAND", key_b) == 1  # but its journal committed


def _wait_for_lock_waiter(world: World) -> None:
    waited = False
    for _ in range(200):
        with world.root() as root:
            row = root.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' "
                "AND datname=%s",
                (world.database,),
            ).fetchone()
            assert row is not None
            waited = bool(row[0])
        if waited:
            break
        time.sleep(0.05)
    assert waited


def test_t03_admin_raise_once_and_the_refusal_audit_survives_the_409(joined: World) -> None:
    world = joined
    pid = _project(world, "t03")
    token = _enroll_admin(world, "t03a")
    path = f"/admin/projects/{pid}/token-budget/raise"
    assert _put_caps(world, token, pid, CAPS_A, "key-t03-0001", '"0"').status_code == 200
    _calls(world, pid, "build-s1-1", 1200)  # the Workflow cap (1000) is reached
    ok = _raise(world, token, path, "build-s1-1", 1500, "key-t03-0002")
    assert ok.status_code == 200, ok.text
    assert ok.json()["cap"] == 1500 and ok.json()["raised_once"] is True
    assert _audit(world, "TOKEN_CAP_RAISED", "key-t03-0002") == 1
    assert _audit(world, "TOKEN_CAP_RAISE_ADMIN_COMMAND", "key-t03-0002") == 1
    assert _caps_row(world, pid)[0] == 1500  # type: ignore[index]
    _calls(world, pid, "build-s1-1", 1000)  # stopped again under the raised cap
    again = _raise(world, token, path, "build-s1-1", 9000, "key-t03-0003")
    assert again.status_code == 409 and "once already" in again.json()["detail"]
    assert _audit(world, "TOKEN_CAP_RAISE_REFUSED", "key-t03-0003") == 1  # the refusal IS audited
    assert _caps_row(world, pid)[0] == 1500  # type: ignore[index]  # and changed nothing
    assert (
        _raise(world, token, path, "build-s1-1", 9000, "key-t03-0003").status_code == 409
    )  # replay
    assert _audit(world, "TOKEN_CAP_RAISE_REFUSED", "key-t03-0003") == 1  # not repeated
    # other refusals are precise and write nothing
    _calls(world, pid, "build-s2-1", 10)
    nope = _raise(world, token, path, "build-unknown", 5000, "key-t03-0004")
    assert nope.status_code == 404
    lower = _raise(world, token, path, "build-s1-1", 100, "key-t03-0005", scope="KNOWLEDGE")
    assert lower.status_code == 409  # the Knowledge cap is not reached: nothing to raise


def test_t04_fde_raise_assigned_unassigned_and_archived(joined: World) -> None:
    world = joined
    fde = _new_fde(world)
    stranger = _new_fde(world)
    pid = _project(world, "t04", assign=fde)
    admin = _enroll_admin(world, "t04a")
    assert _put_caps(world, admin, pid, CAPS_A, "key-t04-0001", '"0"').status_code == 200
    _calls(world, pid, "build-s1-1", 1200)
    path = f"/projects/{pid}/token-budget/raise"
    other = _enroll_fde(world, stranger, "t04s")
    assert _raise(world, other, path, "build-s1-1", 1500, "key-t04-0002").status_code == 404
    assert _caps_row(world, pid)[0] == 1000  # type: ignore[index]
    token = _enroll_fde(world, fde, "t04f")
    ok = _raise(world, token, path, "build-s1-1", 1500, "key-t04-0003")
    assert ok.status_code == 200, ok.text
    assert _audit(world, "TOKEN_CAP_RAISED", "key-t04-0003") == 1
    assert _audit(world, "TOKEN_CAP_RAISE_FDE_COMMAND", "key-t04-0003") == 1
    # the in-transaction guard (not only the route's): an unassigned FDE refused with 404
    with pytest.raises(ApiError) as refused:
        tb_joined.raise_cap_via_runtime(
            _runtime(world),
            _fde_user(stranger, "t04s"),
            uuid.UUID(pid),
            RaiseCap(scope="WORKFLOW", build_id="build-s1-1", tokens=1800),  # type: ignore[arg-type]
            "op-t04-direct",
            role=SessionRole.FDE,
        )
    assert refused.value.status == 404
    with world.root() as root:
        root.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (pid,))
    _calls(world, pid, "build-s1-1", 1500)
    archived = _raise(world, token, path, "build-s1-1", 9000, "key-t04-0004")
    assert archived.status_code == 409  # PROJECT_ARCHIVED, never a raise
    assert _caps_row(world, pid)[0] == 1500  # type: ignore[index]


def test_t05_concurrent_raises_of_one_build_serialise_and_the_second_is_refused(
    joined: World,
) -> None:
    """The row is locked FOR UPDATE: A raises and is held before COMMIT; B (the same build, HTTP)
    waits on the row lock, then sees A's key and is refused 409 (audited), never a second raise."""
    world = joined
    pid = _project(world, "t05")
    token_b = _enroll_admin(world, "t05b")
    _enroll_admin(world, "t05a")
    user_a = _user("t05a")
    assert _put_caps(world, token_b, pid, CAPS_A, "key-t05-0001", '"0"').status_code == 200
    _calls(world, pid, "build-s1-1", 1200)
    path = f"/admin/projects/{pid}/token-budget/raise"
    loser: dict[str, Any] = {}
    thread = threading.Thread(
        target=lambda: loser.__setitem__(
            "res", _raise(world, token_b, path, "build-s1-1", 7000, "key-t05-b")
        )
    )

    def business(session: Any) -> Any:
        out = service.apply_raise_cap(
            session,
            user_a,
            uuid.UUID(pid),
            RaiseCap(scope="WORKFLOW", build_id="build-s1-1", tokens=1500),  # type: ignore[arg-type]
            correlation_id="op-t05-a",
            in_command=True,
        )
        thread.start()
        _wait_for_lock_waiter(world)
        assert "res" not in loser
        return out

    state, refusal = run_joined(
        _runtime(world),
        user_a,
        business,
        command="token_cap_raise_admin",
        payload=[pid, "t05"],
        key="op-t05-a",
    )
    thread.join(60)
    assert refusal is None and state is not None and state.cap == 1500  # A raised
    res = loser["res"]
    assert res.status_code == 409 and "once already" in res.json()["detail"]
    assert _caps_row(world, pid)[0] == 1500  # type: ignore[index]  # exactly one raise
    assert _audit(world, "TOKEN_CAP_RAISED", "op-t05-a") == 1
    assert _audit(world, "TOKEN_CAP_RAISE_REFUSED", "key-t05-b") == 1  # the loser's refusal audited


def test_t06_revocation_first_denies_and_changes_nothing(joined: World) -> None:
    world = joined
    pid = _project(world, "t06")
    token = _enroll_admin(world, "t06a")
    assert _put_caps(world, token, pid, CAPS_A, "key-t06-0001", '"0"').status_code == 200
    assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
    denied = _put_caps(world, token, pid, CAPS_B, "key-t06-0002", '"1"')
    assert denied.status_code == 401
    assert _audit(world, "TOKEN_CAPS_CHANGED", "key-t06-0002") == 0
    assert _caps_row(world, pid)[:2] == (1000, 1)  # type: ignore[index]  # the revoked command changed nothing


def test_t07_command_first_holds_authority_so_revocation_waits_then_wins_afterwards(
    joined: World,
) -> None:
    world = joined
    pid = _project(world, "t07")
    token = _enroll_admin(world, "t07a")
    user = _user("t07a")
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
        return service.apply_put_caps(
            session,
            user,
            uuid.UUID(pid),
            BudgetCaps(**CAPS_A),
            '"0"',
            correlation_id="op-t07-aaaa",
            in_command=True,
        )

    run_joined(
        _runtime(world),
        user,
        business,
        command="token_caps_put",
        payload=[pid, CAPS_A, '"0"'],
        key="op-t07-aaaa",
    )
    thread.join(60)
    assert _caps_row(world, pid)[:2] == (1000, 1)  # type: ignore[index]  # committed first
    assert done.get("status") == 204  # revocation completed only afterwards
    assert _put_caps(world, token, pid, CAPS_B, "key-t07-late", '"1"').status_code == 401
