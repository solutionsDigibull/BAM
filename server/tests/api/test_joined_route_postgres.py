"""Objective #3: the first REAL business mutation through JoinedCustomerCommand on actual restricted
tenant COMMAND logins, real central authority, real admission/lease rows (no synthetic authority).

Reuses the routing-ON `world` fixture. Two-connection races prove command-first and revocation-first."""

import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sbam_api.core.auth import CurrentUser
from sbam_api.db.routing import RoutedSessions, RoutingMode
from sbam_api.identity.joined_runtime import (
    IsolatedEnvironmentBoundary,
    IsolatedRecoveryFence,
    RejectingBoundary,
    open_customer_command,
)
from sbam_api.identity.request_adapters import CustomerAdapterUnavailableError
from sbam_api.identity.session_policy import SessionRole
from sbam_api.identity.session_transactions import Outcome
from sbam_api.projects.joined import create_project_joined
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_contracts.projects import ProjectCreate
from test_auth import ISSUER
from test_db_routing_on_postgres import (  # noqa: F401  (fixtures + helpers)
    ADMIN_A,
    TENANT_A,
    World,
    _gated,
    world,
)

BOUNDARY = IsolatedEnvironmentBoundary("isolated-environment-not-production")
FENCE = IsolatedRecoveryFence()


def _token(world: World, sid: str) -> str:
    return world.realm.token(
        ADMIN_A,
        tenant_id=[str(TENANT_A)],
        sid=sid,
        auth_time=int(datetime.now(UTC).timestamp()),
        azp="sbam-admin",
        acr="2",
        email="a@example.test",
        email_verified=True,
        realm_access={"roles": ["sbam-admin"]},
    )


def _user(sid: str) -> CurrentUser:
    return CurrentUser(
        user_id=ADMIN_A,
        keycloak_sub=str(ADMIN_A),
        tenant_id=TENANT_A,
        roles=frozenset({"sbam-admin"}),
        session_id=sid,
        client_id="sbam-admin",
        acr="2",
        email="a@example.test",
        email_verified=True,
        auth_time=int(datetime.now(UTC).timestamp()),
    )


def _enroll(world: World, sid: str) -> None:
    assert _gated(world, "GET", "/admin/projects", _token(world, sid)).status_code == 200


def _sessions(world: World) -> RoutedSessions:
    return RoutedSessions(world.manager, mode=RoutingMode.ON)


def _count(world: World, name: str) -> int:
    with world.root() as root:
        return int(
            root.execute("SELECT count(*) FROM sbam.projects WHERE name=%s", (name,)).fetchone()[0]
        )


def _run(world: World, sid: str, name: str, op: str) -> Any:
    session = _sessions(world).for_tenant(TENANT_A, PrincipalPurpose.COMMAND)
    try:
        ports = open_customer_command(
            session,
            user=_user(sid),
            issuer=ISSUER,
            required_role=SessionRole.ADMIN,
            boundary=BOUNDARY,
            fence=FENCE,
        )
        return create_project_joined(ports, _user(sid), ProjectCreate(name=name), operation_id=op)
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


def test_j01_default_boundary_rejects_before_any_sql(world: World) -> None:
    session = _sessions(world).for_tenant(TENANT_A, PrincipalPurpose.COMMAND)
    try:
        with pytest.raises(CustomerAdapterUnavailableError):
            open_customer_command(
                session,
                user=_user("j01"),
                issuer=ISSUER,
                required_role=SessionRole.ADMIN,
                boundary=RejectingBoundary(),
                fence=FENCE,
            )
    finally:
        session.close()


def test_j02_real_project_create_commits_business_audit_and_lease_together(world: World) -> None:
    _enroll(world, "j02")
    receipt = _run(world, "j02", "Joined One", "op-j02-" + uuid.uuid4().hex[:8])
    assert receipt.security.outcome == Outcome.ALLOW, receipt
    assert receipt.value is not None and _count(world, "Joined One") == 1
    with world.root() as root:
        assert root.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action='PROJECT_CREATE_COMMAND' "
            "AND correlation_id LIKE 'op-j02-%'"
        ).fetchone() == (1,)


def test_j03_revoked_session_denies_and_commits_no_business(world: World) -> None:
    _enroll(world, "j03")
    token = _token(world, "j03")
    assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
    with pytest.raises(Exception):  # noqa: B017,PT011  capture fails closed (SBAUT) when revoked
        _run(world, "j03", "Joined Revoked", "op-j03-" + uuid.uuid4().hex[:8])
    assert _count(world, "Joined Revoked") == 0


def test_j04_two_connection_revocation_race_never_commits_after_revocation(world: World) -> None:
    """Command holds R0 FOR SHARE; a concurrent revocation must wait for it (command-first), or win
    first (revocation-first) and the command is refused. In neither order may business survive a
    revocation that committed before the command's own commit snapshot."""
    time.sleep(1.2)  # j03's logout-all advanced the authentication horizon to its own second
    _enroll(world, "j04")
    token = _token(world, "j04")
    outcome: dict[str, Any] = {}

    def command() -> None:
        try:
            outcome["receipt"] = _run(world, "j04", "Joined Race", "op-j04-" + uuid.uuid4().hex[:8])
        except Exception as exc:  # noqa: BLE001
            outcome["error"] = exc

    def revoke() -> None:
        outcome["revoke"] = _gated(world, "POST", "/auth/logout-all", token).status_code

    threads = [threading.Thread(target=command), threading.Thread(target=revoke)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert outcome.get("revoke") == 204
    committed = _count(world, "Joined Race")
    if "receipt" in outcome and outcome["receipt"].security.outcome == Outcome.ALLOW:
        assert committed == 1  # command-first: committed before revocation took effect
    else:
        assert committed == 0  # revocation-first: nothing committed
    # after both, the session is revoked: a NEW command is always refused
    with pytest.raises(Exception):  # noqa: B017,PT011
        _run(world, "j04", "Joined After", "op-j04-b-" + uuid.uuid4().hex[:8])
    assert _count(world, "Joined After") == 0


def test_j05_command_first_holds_r0_so_revocation_waits_then_wins_afterwards(world: World) -> None:
    """Deterministic ordering: the command holds R0/R1 FOR SHARE to COMMIT, a concurrent logout-all
    must WAIT (observed in pg_locks) and only then revoke; the command's business commits first and
    every later command is refused."""
    time.sleep(1.2)
    _enroll(world, "j05")
    token = _token(world, "j05")
    session = _sessions(world).for_tenant(TENANT_A, PrincipalPurpose.COMMAND)
    done: dict[str, Any] = {}
    try:
        ports = open_customer_command(
            session,
            user=_user("j05"),
            issuer=ISSUER,
            required_role=SessionRole.ADMIN,
            boundary=BOUNDARY,
            fence=FENCE,
        )
        thread = threading.Thread(
            target=lambda: done.__setitem__(
                "status", _gated(world, "POST", "/auth/logout-all", token).status_code
            )
        )
        thread.start()
        waited = False
        for _ in range(100):  # the revoker must be blocked behind our R0 share lock
            with world.root() as root:
                waited = bool(
                    root.execute(
                        "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type='Lock' "
                        "AND datname=%s",
                        (world.database,),
                    ).fetchone()[0]
                )
            if waited:
                break
            time.sleep(0.05)
        assert waited and "status" not in done  # revocation is waiting, not yet committed
        receipt = create_project_joined(
            ports, _user("j05"), ProjectCreate(name="Joined Ordered"), operation_id="op-j05"
        )
    finally:
        session.close()
    thread.join(60)
    assert receipt.security.outcome == Outcome.ALLOW and _count(world, "Joined Ordered") == 1
    assert done.get("status") == 204  # revocation completed only after the command committed
    with pytest.raises(Exception):  # noqa: B017,PT011
        _run(world, "j05", "Joined Late", "op-j05-late")
    assert _count(world, "Joined Late") == 0


def test_j06_http_route_uses_joined_command_when_runtime_is_mounted(world: World) -> None:
    from sbam_api.identity.joined_runtime import JoinedCommandRuntime

    time.sleep(1.2)
    app = world.gated.app
    assert getattr(app.state, "joined_commands", None) is None  # default OFF: current guarded path
    app.state.joined_commands = JoinedCommandRuntime(_sessions(world), ISSUER, BOUNDARY, FENCE)
    try:
        token = _token(world, "j06")
        headers = {"Idempotency-Key": "key-j06-0001"}
        made = _gated(
            world, "POST", "/admin/projects", token, json={"name": "Joined HTTP"}, headers=headers
        )
        assert made.status_code == 201, made.text
        assert made.json()["name"] == "Joined HTTP" and _count(world, "Joined HTTP") == 1
        again = _gated(
            world, "POST", "/admin/projects", token, json={"name": "Joined HTTP"}, headers=headers
        )
        assert again.status_code == 409 and _count(world, "Joined HTTP") == 1  # replay, no repeat
        assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
        denied = _gated(world, "POST", "/admin/projects", token, json={"name": "Joined HTTP 2"})
        assert denied.status_code == 401 and _count(world, "Joined HTTP 2") == 0
    finally:
        app.state.joined_commands = None
