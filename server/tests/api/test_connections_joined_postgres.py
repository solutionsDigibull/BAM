# ruff: noqa: F811, E501, S105
"""PRIVATE_ACTOR: the connection writers (set value, clear value, update entry) written ATOMICALLY with
the caller's current session authority on the PRIVATE-purpose root, through the joined command.

`project_connections` holds sealed secrets: only a PRIVATE principal touches it. Also proven here: the
journaled command digest never depends on the secret value (same key + different value is a refused
replay that stores nothing), and the sealed value never reaches the audit rows or the response.
Reuses the routing-ON `world` fixture (needs the owned qualification DSN, like the j-tests)."""

import threading
import time
import uuid
from typing import Any, cast

import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sbam_api.connections import joined as cn_joined
from sbam_api.connections import service, ssrf
from sbam_api.connections.keys import keyring_from_settings
from sbam_api.core.conventions import ApiError
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects.joined import require_fde_active
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_contracts.connections import ConnectionTestOutcome
from test_db_routing_on_postgres import (  # noqa: F401  (fixtures + helpers)
    TENANT_A,
    World,
    _gated,
    world,
)
from test_joined_route_postgres import _runtime
from test_token_budget_joined_postgres import _project, _wait_for_lock_waiter
from test_workflows_joined_postgres import _enroll_fde, _fde_user, _new_fde

KEYS = "*k1:QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVowMTIzNDU="
SECRET_A = "s3cr3t-value-AAAA-1111"
SECRET_B = "s3cr3t-value-BBBB-2222"


def _app(world: World) -> FastAPI:
    return cast(FastAPI, world.gated.app)


@pytest.fixture
def joined(world: World) -> Any:
    time.sleep(1.2)  # a previous test's logout-all advanced the authentication horizon
    app = _app(world)
    app.state.settings.secrets_keys = SecretStr(KEYS)
    app.state.joined_commands = _runtime(world)
    yield world
    app.state.joined_commands = None


def _url(pid: str, name: str, suffix: str = "") -> str:
    return f"/projects/{pid}/connections/{name}{suffix}"


def _send(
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


def _row(world: World, pid: str, name: str) -> tuple[Any, ...] | None:
    with world.root() as root:
        return root.execute(
            "SELECT row_version, value_version, ciphertext IS NOT NULL, key_id, masked_tail "
            "FROM sbam.project_connections WHERE tenant_id=%s AND project_id=%s AND name=%s",
            (TENANT_A, pid, name),
        ).fetchone()


def _audit(world: World, action: str, correlation: str) -> int:
    with world.root() as root:
        row = root.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND correlation_id=%s",
            (action, correlation),
        )
        result = row.fetchone()
        assert result is not None and isinstance(result[0], int)
        return result[0]


def _leak(world: World, needle: str) -> int:
    """Rows in the audit log (any column) that mention the secret."""
    with world.root() as root:
        row = root.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE row_to_json(audit_log)::text LIKE %s",
            (f"%{needle}%",),
        )
        result = row.fetchone()
        assert result is not None and isinstance(result[0], int)
        return result[0]


def test_c01_default_off_then_joined_set_clear_update(world: World) -> None:
    time.sleep(1.2)
    fde = _new_fde(world)
    pid = _project(world, "c01", assign=fde)
    token = _enroll_fde(world, fde, "c01f")
    app = _app(world)
    app.state.settings.secrets_keys = SecretStr(KEYS)
    app.state.joined_commands = None
    name = "C01_API_KEY"
    try:
        off = _send(
            world, token, "PUT", _url(pid, name, "/value"), json={"value": SECRET_A}, if_match='"0"'
        )
        assert off.status_code == 200, off.text  # runtime absent: current guarded path
        tag = off.headers["etag"]
        app.state.joined_commands = _runtime(world)
        key = "key-c01-set"
        ok = _send(
            world,
            token,
            "PUT",
            _url(pid, name, "/value"),
            json={"value": SECRET_B},
            key=key,
            if_match=tag,
        )
        assert ok.status_code == 200, ok.text  # a joined command on the PRIVATE root
        assert SECRET_B not in ok.text and SECRET_A not in ok.text  # write-only: never echoed
        assert (
            _audit(world, "CONNECTION_VALUE_SET", key) == 1
        )  # business audit shares the operation id
        assert _audit(world, "CONNECTION_SET_VALUE_COMMAND", key) == 1  # and the command's own row
        assert _leak(world, SECRET_A) == 0 and _leak(world, SECRET_B) == 0  # never in any audit row
        row = _row(world, pid, name)
        assert row is not None and row[1] == 2 and row[2] is True  # value_version bumped, sealed
        replay = _send(
            world,
            token,
            "PUT",
            _url(pid, name, "/value"),
            json={"value": SECRET_B},
            key=key,
            if_match=tag,
        )
        assert replay.status_code == 409  # replay: nothing repeated
        # the digest never includes the value: the SAME key with a DIFFERENT value is still a replay
        other = _send(
            world,
            token,
            "PUT",
            _url(pid, name, "/value"),
            json={"value": SECRET_A},
            key=key,
            if_match=tag,
        )
        assert other.status_code == 409
        assert _row(world, pid, name) == row  # and stored nothing
        tag2 = ok.headers["etag"]
        assert (
            _send(
                world,
                token,
                "PUT",
                _url(pid, name, "/value"),
                json={"value": SECRET_A},
                key="key-c01-428",
            ).status_code
            == 428
        )
        assert (
            _send(
                world,
                token,
                "PUT",
                _url(pid, name, "/value"),
                json={"value": SECRET_A},
                key="key-c01-412",
                if_match='"99"',
            ).status_code
            == 412
        )
        upd = _send(
            world,
            token,
            "PUT",
            _url(pid, name),
            json={"purpose": "Payments gateway", "where_to_get": "Vault"},
            key="key-c01-upd",
            if_match=tag2,
        )
        assert upd.status_code == 200, upd.text
        assert _audit(world, "CONNECTION_UPDATED", "key-c01-upd") == 1
        tag3 = upd.headers["etag"]
        clr = _send(
            world, token, "DELETE", _url(pid, name, "/value"), key="key-c01-clr", if_match=tag3
        )
        assert clr.status_code == 200, clr.text
        assert _audit(world, "CONNECTION_VALUE_CLEARED", "key-c01-clr") == 1
        after = _row(world, pid, name)
        assert (
            after is not None and after[2] is False and after[3] is None
        )  # no ciphertext, no key id
    finally:
        app.state.joined_commands = None


def test_c02_a_stranger_cannot_reach_another_fdes_connection(joined: World) -> None:
    world = joined
    fde = _new_fde(world)
    stranger = _new_fde(world)
    pid = _project(world, "c02", assign=fde)
    token = _enroll_fde(world, fde, "c02f")
    name = "C02_API_KEY"
    assert (
        _send(
            world,
            token,
            "PUT",
            _url(pid, name, "/value"),
            json={"value": SECRET_A},
            key="key-c02-1",
            if_match='"0"',
        ).status_code
        == 200
    )
    other = _enroll_fde(world, stranger, "c02s")
    assert (
        _send(
            world,
            other,
            "PUT",
            _url(pid, name, "/value"),
            json={"value": SECRET_B},
            key="key-c02-2",
            if_match='"1"',
        ).status_code
        == 404
    )  # route
    with pytest.raises(ApiError) as refused:  # and the command's own in-transaction guard
        cn_joined.set_value_via_runtime(
            _runtime(world),
            _fde_user(stranger, "c02s"),
            uuid.UUID(pid),
            name,
            SECRET_B,
            keyring=keyring_from_settings(_app(world).state.settings),
            if_match='"1"',
            key="op-c02-direct",
        )
    assert refused.value.status == 404
    row = _row(world, pid, name)
    assert row is not None and row[1] == 1  # untouched


def test_c03_first_write_race_loser_is_a_precise_412_never_a_503(joined: World) -> None:
    """A (a joined command on the PRIVATE root) creates the entry and is held before COMMIT; B (HTTP)
    creates the same name and blocks on the unique index; after A commits B gets the savepoint 412.
    """
    world = joined
    fde = _new_fde(world)
    pid = _project(world, "c03", assign=fde)
    token_b = _enroll_fde(world, fde, "c03b")
    _enroll_fde(world, fde, "c03a")
    user_a = _fde_user(fde, "c03a")
    name = "C03_API_KEY"
    keyring = keyring_from_settings(_app(world).state.settings)
    loser: dict[str, Any] = {}
    thread = threading.Thread(
        target=lambda: loser.__setitem__(
            "res",
            _send(
                world,
                token_b,
                "PUT",
                _url(pid, name, "/value"),
                json={"value": SECRET_B},
                key="key-c03-b",
                if_match='"0"',
            ),
        )
    )

    def business(session: Any) -> Any:
        require_fde_active(session, user_a, uuid.UUID(pid))
        with operation_correlation("op-c03-a"):
            out = service.apply_set_value(
                session,
                user_a.context(uuid.UUID(pid)),
                str(user_a.user_id),
                name,
                SECRET_A,
                keyring=keyring,
                if_match='"0"',
                in_command=True,
            )
        thread.start()
        _wait_for_lock_waiter(world)
        assert "res" not in loser
        return out

    run_joined(
        _runtime(world),
        user_a,
        business,
        command="connection_set_value",
        payload=["c03"],
        key="op-c03-a",
        role=SessionRole.FDE,
        purpose=PrincipalPurpose.PRIVATE,
    )
    thread.join(60)
    assert loser["res"].status_code == 412, loser["res"].text
    row = _row(world, pid, name)
    assert row is not None and row[1] == 1  # the winner's value stands
    assert _audit(world, "CONNECTION_VALUE_SET", "key-c03-b") == 0


def test_c04_revocation_first_denies_and_stores_nothing(joined: World) -> None:
    world = joined
    fde = _new_fde(world)
    pid = _project(world, "c04", assign=fde)
    token = _enroll_fde(world, fde, "c04f")
    name = "C04_API_KEY"
    assert (
        _send(
            world,
            token,
            "PUT",
            _url(pid, name, "/value"),
            json={"value": SECRET_A},
            key="key-c04-1",
            if_match='"0"',
        ).status_code
        == 200
    )
    assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
    denied = _send(
        world,
        token,
        "PUT",
        _url(pid, name, "/value"),
        json={"value": SECRET_B},
        key="key-c04-2",
        if_match='"1"',
    )
    assert denied.status_code == 401
    row = _row(world, pid, name)
    assert row is not None and row[1] == 1  # the revoked command stored nothing
    assert _audit(world, "CONNECTION_VALUE_SET", "key-c04-2") == 0


def test_c05_command_first_holds_authority_so_revocation_waits_then_wins_afterwards(
    joined: World,
) -> None:
    """The ATOMICITY this exists for: a secret write holds R0/R1 to COMMIT, a concurrent logout-all
    must WAIT (observed in pg_locks); the value commits first, revocation completes after."""
    world = joined
    fde = _new_fde(world)
    pid = _project(world, "c05", assign=fde)
    token = _enroll_fde(world, fde, "c05f")
    user = _fde_user(fde, "c05f")
    name = "C05_API_KEY"
    keyring = keyring_from_settings(_app(world).state.settings)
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
        require_fde_active(session, user, uuid.UUID(pid))
        with operation_correlation("op-c05-aaaa"):
            return service.apply_set_value(
                session,
                user.context(uuid.UUID(pid)),
                str(user.user_id),
                name,
                SECRET_A,
                keyring=keyring,
                if_match='"0"',
                in_command=True,
            )

    run_joined(
        _runtime(world),
        user,
        business,
        command="connection_set_value",
        payload=["c05"],
        key="op-c05-aaaa",
        role=SessionRole.FDE,
        purpose=PrincipalPurpose.PRIVATE,
    )
    thread.join(60)
    row = _row(world, pid, name)
    assert row is not None and row[2] is True  # committed first
    assert done.get("status") == 204  # revocation completed only afterwards
    late = _send(
        world,
        token,
        "PUT",
        _url(pid, name, "/value"),
        json={"value": SECRET_B},
        key="key-c05-late",
        if_match='"1"',
    )
    assert late.status_code == 401


def _test_row(world: World, pid: str, name: str) -> tuple[Any, ...] | None:
    with world.root() as root:
        return root.execute(
            "SELECT last_test_code, tested_value_version FROM sbam.project_connections "
            "WHERE tenant_id=%s AND project_id=%s AND name=%s",
            (TENANT_A, pid, name),
        ).fetchone()


def test_c06_revoked_mid_probe_refuses_and_stores_no_test_result(joined: World) -> None:
    """record_test's write is a joined command too (#customer_command): the probe itself holds no
    lock (`probe_connection` releases it before the SSRF-guarded call), so a revocation that lands
    WHILE the probe is out must still be caught when the write is attempted afterwards — the plain
    FastAPI auth dependency only guards entry to the route, not what happens after a slow call."""
    world = joined
    fde = _new_fde(world)
    pid = _project(world, "c06", assign=fde)
    token = _enroll_fde(world, fde, "c06f")
    app = _app(world)
    name = "C06_API_KEY"
    set_resp = _send(
        world,
        token,
        "PUT",
        _url(pid, name, "/value"),
        json={"value": SECRET_A},
        key="key-c06-set",
        if_match='"0"',
    )
    assert set_resp.status_code == 200, set_resp.text
    cfg = {"url": "https://c06.example.com/ping", "method": "GET", "auth": "BEARER"}
    upd = _send(
        world,
        token,
        "PUT",
        _url(pid, name),
        json={"test_mode": "HTTP", "test_config": cfg},
        key="key-c06-upd",
        if_match=set_resp.headers["etag"],
    )
    assert upd.status_code == 200, upd.text

    def always_ok(config: Any, value: str) -> ssrf.ProbeResult:
        return ssrf.ProbeResult(outcome=ConnectionTestOutcome.OK, http_status_class=2)

    def revoke_mid_flight(config: Any, value: str) -> ssrf.ProbeResult:
        # The probe is out; the row lock is already released (`probe_connection`). A revocation
        # landing right now must still be caught when the command tries to write its result.
        assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
        return ssrf.ProbeResult(outcome=ConnectionTestOutcome.OK, http_status_class=2)

    try:
        app.state.connection_probe = always_ok
        baseline = _send(world, token, "POST", _url(pid, name, "/test"), key="key-c06-test-1")
        assert baseline.status_code == 200, baseline.text
        assert baseline.json()["outcome"] == "OK"
        good_row = _test_row(world, pid, name)
        assert good_row is not None and good_row[0] == "OK" and good_row[1] == 1

        app.state.connection_probe = revoke_mid_flight
        denied = _send(world, token, "POST", _url(pid, name, "/test"), key="key-c06-test-2")
    finally:
        app.state.connection_probe = None
    assert denied.status_code == 401, denied.text
    after = _test_row(world, pid, name)
    assert after == good_row  # the revoked attempt stored nothing
    assert _audit(world, "CONNECTION_TESTED", "key-c06-test-2") == 0
