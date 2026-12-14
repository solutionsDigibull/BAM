# ruff: noqa: F811, S608
"""Batch 2: the admin singleton PUTs (licences, system settings, SRIM defaults) and the SRIM reset
through the JOINED customer command, on real restricted COMMAND logins.

Default OFF stays the guarded path; with `app.state.joined_commands` set each route runs one joined
command (ADMIN role, tenant-context lease). The first-save race is a savepoint around the insert:
the loser is a precise 412 (never a 503) and the winner's command is untouched.
Reuses the routing-ON `world` fixture (needs the owned qualification DSN, like the j-tests)."""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from sbam_api.admin_licenses import service as licenses_service
from sbam_api.core.joined_command import run_joined
from sbam_contracts.admin_licenses import DEFAULT_LICENSES, Licenses
from sbam_contracts.admin_settings import DEFAULT_SYSTEM_SETTINGS
from sbam_contracts.manifest import TEMPORAL_ROUTER
from test_db_routing_on_postgres import (  # noqa: F401  (fixtures + helpers)
    TENANT_A,
    World,
    _gated,
    world,
)
from test_joined_route_postgres import _runtime, _token, _user

LICENSES = [r.model_dump(mode="json") for r in DEFAULT_LICENSES]
SETTINGS = [r.model_dump(mode="json") for r in DEFAULT_SYSTEM_SETTINGS]
SRIM_A: dict[str, Any] = {
    "orchestration": {"router": TEMPORAL_ROUTER, "trigger": "Acme_Trigger"},
    "execution": {"engine": "Acme_Engine"},
    "gateway": {"route_via": "Acme_Gateway"},
    "persistence": {"database": "Acme_DB", "action": "Acme_SQL"},
    "audit": {"telemetry": "Acme_Audit"},
    "ui": {"target": "Acme_Canvas", "method": "Acme_Widgets"},
}
SRIM_B: dict[str, Any] = {**SRIM_A, "execution": {"engine": "Other_Engine"}}


def _settings(value: str) -> dict[str, Any]:
    rows = [{**r, "value": value} if r["setting_id"] == "SET-05" else dict(r) for r in SETTINGS]
    return {"rows": rows}


@dataclass(frozen=True)
class Spec:
    name: str
    path: str
    table: str
    column: str  # the JSONB column a root INSERT must fill
    action: str  # the business audit action
    command: str  # run_joined command name (its own audit row is <COMMAND>_COMMAND)
    a: Callable[[], Any]
    b: Callable[[], Any]


SPECS = [
    Spec(
        "licenses",
        "/admin/licenses",
        "tenant_licenses",
        "rows",
        "LICENSES_UPDATED",
        "admin_licenses_put",
        lambda: {"rows": LICENSES[:2]},
        lambda: {
            "rows": [
                *LICENSES[:2],
                {"id": "row-new", "license_id": "LIC-06", "plan": "Slack Pro"},
            ]
        },
    ),
    Spec(
        "settings",
        "/admin/settings",
        "tenant_system_settings",
        "rows",
        "SYSTEM_SETTINGS_UPDATED",
        "admin_settings_put",
        lambda: _settings("15 min"),
        lambda: _settings("20 min"),
    ),
    Spec(
        "srim",
        "/admin/srim-defaults",
        "tenant_srim_defaults",
        "defaults",
        "SRIM_DEFAULTS_UPDATED",
        "srim_defaults_put",
        lambda: SRIM_A,
        lambda: SRIM_B,
    ),
]
IDS = [s.name for s in SPECS]


def _clean(world: World, spec: Spec) -> None:
    with world.root() as root:
        root.execute(f"DELETE FROM sbam.{spec.table} WHERE tenant_id=%s", (TENANT_A,))


def _rows(world: World, spec: Spec) -> int:
    with world.root() as root:
        row = root.execute(
            f"SELECT count(*) FROM sbam.{spec.table} WHERE tenant_id=%s", (TENANT_A,)
        ).fetchone()
        assert row is not None and isinstance(row[0], int)
        return row[0]


def _audit(world: World, action: str, correlation: str) -> int:
    with world.root() as root:
        row = root.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND correlation_id=%s",
            (action, correlation),
        )
        result = row.fetchone()
        assert result is not None and isinstance(result[0], int)
        return result[0]


def _put(
    world: World,
    token: str,
    spec: Spec,
    body: Any,
    key: str | None,
    if_match: str | None,
    method: str = "PUT",
) -> Any:
    headers: dict[str, str] = {}
    if key is not None:
        headers["Idempotency-Key"] = key
    if if_match is not None:
        headers["If-Match"] = if_match
    return _gated(world, method, spec.path, token, json=body, headers=headers)


def _enroll(world: World, sid: str) -> str:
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


@pytest.mark.parametrize("spec", SPECS, ids=IDS)
def test_s01_default_off_then_joined_commits_business_audit_and_command_together(
    world: World, spec: Spec
) -> None:
    time.sleep(1.2)
    _clean(world, spec)
    app = world.gated_app
    app.state.joined_commands = None
    try:
        token = _enroll(world, "s01-" + spec.name)
        off = _put(world, token, spec, spec.a(), None, '"0"')
        assert off.status_code == 200, off.text  # runtime absent: current guarded path
        assert off.headers["etag"] == '"1"'
        app.state.joined_commands = _runtime(world)
        key = "key-s01-" + spec.name
        ok = _put(world, token, spec, spec.b(), key, '"1"')
        assert ok.status_code == 200, ok.text
        assert ok.headers["etag"] == '"2"'
        assert _audit(world, spec.action, key) == 1  # business audit shares the operation id
        assert _audit(world, spec.command.upper() + "_COMMAND", key) == 1  # and the command's own
        again = _put(world, token, spec, spec.b(), key, '"1"')
        assert again.status_code == 409  # replay: nothing repeated
        assert _audit(world, spec.action, key) == 1
        noop_key = key + "-noop"
        noop = _put(world, token, spec, spec.b(), noop_key, '"2"')
        assert noop.status_code == 200 and noop.headers["etag"] == '"2"'  # unchanged body
        assert _audit(world, spec.action, noop_key) == 0  # writes nothing, audits nothing
    finally:
        app.state.joined_commands = None
        _clean(world, spec)


@pytest.mark.parametrize("spec", SPECS, ids=IDS)
def test_s02_precise_business_errors_survive_the_joined_runner(joined: World, spec: Spec) -> None:
    world = joined
    _clean(world, spec)
    token = _enroll(world, "s02-" + spec.name)
    assert _put(world, token, spec, spec.a(), "key-s02-0001-" + spec.name, None).status_code == 428
    assert _put(world, token, spec, spec.a(), "key-s02-0002-" + spec.name, '"9"').status_code == 412
    assert _rows(world, spec) == 0  # refused: nothing stored
    assert _put(world, token, spec, spec.a(), "key-s02-0003-" + spec.name, '"0"').status_code == 200
    assert _put(world, token, spec, spec.b(), "key-s02-0004-" + spec.name, '"0"').status_code == 412
    assert _audit(world, spec.action, "key-s02-0004-" + spec.name) == 0
    _clean(world, spec)


@pytest.mark.parametrize("spec", SPECS, ids=IDS)
def test_s03_first_save_race_loser_is_a_precise_412_never_a_503(joined: World, spec: Spec) -> None:
    """Both writers read 'no row'. Writer A (a joined command) inserts and is held before COMMIT;
    writer B (HTTP, joined) blocks on the unique index behind A's uncommitted row. When A commits,
    B's insert fails: the savepoint maps it to 412 and B's command still journals cleanly."""
    world = joined
    _clean(world, spec)
    token_b = _enroll(world, "s03b-" + spec.name)
    _enroll(world, "s03a-" + spec.name)
    user_a = _user("s03a-" + spec.name)
    loser: dict[str, Any] = {}
    key_b = "key-s03-b-" + spec.name

    def writer_b() -> None:
        loser["res"] = _put(world, token_b, spec, spec.b(), key_b, '"0"')

    thread = threading.Thread(target=writer_b)

    def business(session: Any) -> Any:
        out = _apply_a(session, user_a, spec)  # inserts the singleton row; not committed yet
        thread.start()
        waited = False
        for _ in range(200):  # B must be blocked behind A's uncommitted unique entry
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
        assert waited and "res" not in loser
        return out

    got = run_joined(
        _runtime(world),
        user_a,
        business,
        command=spec.command,
        payload=[spec.a(), '"0"'],
        key="op-s03-a-" + spec.name,
    )
    thread.join(60)
    assert got is not None  # A (the winner) committed
    res = loser["res"]
    assert res.status_code == 412, res.text  # B: precise precondition failure, not a 503
    assert _rows(world, spec) == 1
    assert _audit(world, spec.action, key_b) == 0  # the loser's business wrote nothing
    assert _audit(world, spec.command.upper() + "_COMMAND", key_b) == 1  # but its journal committed
    _clean(world, spec)


def _apply_a(session: Any, user: Any, spec: Spec) -> Any:
    """Writer A's business: the real apply_put of this spec (flush only)."""
    from sbam_api.admin_settings import service as settings_service
    from sbam_api.srim_defaults import service as srim_service
    from sbam_contracts.admin_settings import SystemSettings
    from sbam_contracts.manifest import SrimRuntimeDefaults

    op = "op-s03-a-" + spec.name
    if spec.name == "licenses":
        return licenses_service.apply_put(
            session,
            user,
            Licenses.model_validate(spec.a()),
            '"0"',
            correlation_id=op,
            savepoint=True,
        )
    if spec.name == "settings":
        return settings_service.apply_put(
            session,
            user,
            SystemSettings.model_validate(spec.a()),
            '"0"',
            correlation_id=op,
            savepoint=True,
        )
    return srim_service.apply_put(
        session,
        user,
        SrimRuntimeDefaults.model_validate(spec.a()),
        '"0"',
        correlation_id=op,
        savepoint=True,
    )


@pytest.mark.parametrize("spec", SPECS, ids=IDS)
def test_s04_revocation_first_denies_and_changes_nothing(joined: World, spec: Spec) -> None:
    world = joined
    _clean(world, spec)
    token = _enroll(world, "s04-" + spec.name)
    ok = _put(world, token, spec, spec.a(), "key-s04-0001-" + spec.name, '"0"')
    assert ok.status_code == 200, ok.text  # an enrolled session's joined command succeeds
    assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
    key = "key-s04-0002-" + spec.name
    denied = _put(world, token, spec, spec.b(), key, '"1"')
    assert denied.status_code == 401
    assert _audit(world, spec.action, key) == 0
    with world.root() as root:
        version = root.execute(
            f"SELECT row_version FROM sbam.{spec.table} WHERE tenant_id=%s", (TENANT_A,)
        ).fetchone()
    assert version == (1,)  # the revoked command changed nothing
    _clean(world, spec)


def test_s05_command_first_holds_authority_so_revocation_waits_then_wins_afterwards(
    joined: World,
) -> None:
    """The mechanism is shared by all three writers: the command holds R0/R1 (and the row lock) to
    COMMIT; a concurrent logout-all must WAIT (observed in pg_locks) and revoke only afterwards."""
    world = joined
    spec = SPECS[0]
    _clean(world, spec)
    token = _enroll(world, "s05")
    user = _user("s05")
    done: dict[str, Any] = {}
    thread = threading.Thread(
        target=lambda: done.__setitem__(
            "status", _gated(world, "POST", "/auth/logout-all", token).status_code
        )
    )

    def business(session: Any) -> Any:
        thread.start()
        waited = False
        for _ in range(100):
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
        assert waited and "status" not in done  # revocation waiting, not yet committed
        return licenses_service.apply_put(
            session, user, Licenses.model_validate(spec.a()), '"0"', correlation_id="op-s05-aaaa"
        )

    run_joined(
        _runtime(world),
        user,
        business,
        command=spec.command,
        payload=[spec.a(), '"0"'],
        key="op-s05-aaaa",
    )
    thread.join(60)
    assert _rows(world, spec) == 1  # the command committed first
    assert done.get("status") == 204  # revocation completed only afterwards
    late = _put(world, token, spec, spec.b(), "key-s05-late", '"1"')
    assert late.status_code == 401  # every later command is refused
    _clean(world, spec)


def test_s06_srim_validation_and_reset(joined: World) -> None:
    world = joined
    spec = SPECS[2]
    _clean(world, spec)
    token = _enroll(world, "s06")
    legacy = {**SRIM_A, "orchestration": {"router": "Dify_Dynamic_Master_Router", "trigger": "T"}}
    bad = _put(world, token, spec, legacy, "key-s06-0001", '"0"')
    assert bad.status_code == 422 and _rows(world, spec) == 0  # precise 422, nothing stored
    assert _put(world, token, spec, SRIM_A, "key-s06-0002", '"0"').status_code == 200
    stale = _put(world, token, spec, None, "key-s06-0003", '"9"', method="DELETE")
    assert stale.status_code == 412 and _rows(world, spec) == 1
    reset = _put(world, token, spec, None, "key-s06-0004", '"1"', method="DELETE")
    assert reset.status_code == 200, reset.text
    assert reset.json()["is_default"] is True and reset.headers["etag"] == '"0"'
    assert _rows(world, spec) == 0
    assert _audit(world, "SRIM_DEFAULTS_RESET", "key-s06-0004") == 1
    assert _audit(world, "SRIM_DEFAULTS_RESET_COMMAND", "key-s06-0004") == 1
    replay = _put(world, token, spec, None, "key-s06-0004", '"1"', method="DELETE")
    assert replay.status_code == 409  # replay: nothing repeated
    again = _put(world, token, spec, None, "key-s06-0005", '"0"', method="DELETE")
    assert again.status_code == 200  # idempotent when there is no row
    assert _audit(world, "SRIM_DEFAULTS_RESET", "key-s06-0005") == 0
    _clean(world, spec)
