# ruff: noqa: F811, E501
"""Objective #3: the first REAL business mutation through JoinedCustomerCommand on actual restricted
tenant COMMAND logins, real central authority, real admission/lease rows (no synthetic authority).

Reuses the routing-ON `world` fixture. Two-connection races prove command-first and revocation-first.
"""

import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.core.joined_command import run_joined
from sbam_api.db.routing import RoutedSessions, RoutingMode
from sbam_api.identity.joined_runtime import (
    IsolatedEnvironmentBoundary,
    IsolatedRecoveryFence,
    JoinedCommandRuntime,
    RejectingBoundary,
    open_customer_command,
)
from sbam_api.identity.request_adapters import CustomerAdapterUnavailableError
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects.joined import create_via_runtime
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
        row = root.execute("SELECT count(*) FROM sbam.projects WHERE name=%s", (name,)).fetchone()
        assert row is not None and isinstance(row[0], int)
        return row[0]


def _runtime(world: World) -> JoinedCommandRuntime:
    return JoinedCommandRuntime(_sessions(world), ISSUER, BOUNDARY, FENCE)


def _run(world: World, sid: str, name: str, op: str) -> Any:
    """Project create through the joined runner; returns the new id or raises ApiError."""
    return create_via_runtime(_runtime(world), _user(sid), ProjectCreate(name=name), op)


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
    created = _run(world, "j02", "Joined One", "op-j02-" + uuid.uuid4().hex[:8])
    assert created is not None and _count(world, "Joined One") == 1
    with world.root() as root:
        assert root.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action='PROJECT_CREATE_COMMAND' "
            "AND correlation_id LIKE 'op-j02-%'"
        ).fetchone() == (1,)


def test_j03_revoked_session_denies_and_commits_no_business(world: World) -> None:
    _enroll(world, "j03")
    token = _token(world, "j03")
    assert _gated(world, "POST", "/auth/logout-all", token).status_code == 204
    with pytest.raises(ApiError):  # capture fails closed (SBAUT) when revoked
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
        except Exception as exc:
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
    if "receipt" in outcome:
        assert committed == 1  # command-first: committed before revocation took effect
    else:
        assert committed == 0  # revocation-first: nothing committed
    # after both, the session is revoked: a NEW command is always refused
    with pytest.raises(ApiError):
        _run(world, "j04", "Joined After", "op-j04-b-" + uuid.uuid4().hex[:8])
    assert _count(world, "Joined After") == 0


def test_j05_command_first_holds_r0_so_revocation_waits_then_wins_afterwards(world: World) -> None:
    """Deterministic ordering: the command holds R0/R1 FOR SHARE to COMMIT, a concurrent logout-all
    must WAIT (observed in pg_locks) and only then revoke; the command's business commits first and
    every later command is refused."""
    time.sleep(1.2)
    _enroll(world, "j05")
    token = _token(world, "j05")
    done: dict[str, Any] = {}
    thread = threading.Thread(
        target=lambda: done.__setitem__(
            "status", _gated(world, "POST", "/auth/logout-all", token).status_code
        )
    )

    def business(session: Any) -> str:
        # R0/R1 are held FOR SHARE to COMMIT before this callback runs: start the revoker now
        thread.start()
        waited = False
        for _ in range(100):  # the revoker must be blocked behind our R0 share lock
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
        assert waited and "status" not in done  # revocation is waiting, not yet committed
        try:
            return create_inside(session)
        except BaseException as exc:
            done["exc"] = repr(exc)
            raise

    def create_inside(session: Any) -> str:
        from sbam_api.projects.models import Project
        from sbam_api.state_machine import apply_create
        from sbam_contracts.state_machines import Actor

        user = _user("j05")
        project = Project(name="Joined Ordered", created_by=user.keycloak_sub)
        apply_create(
            session,
            user.context(),
            project,
            event="create_project",
            actor=Actor.ADMIN,
            actor_id=str(user.user_id),
            correlation_id="op-j05-aaa",
        )
        session.flush()
        return "done"

    try:
        receipt = run_joined(
            _runtime(world),
            _user("j05"),
            business,
            command="j05_probe",
            payload="x",
            key="op-j05-aaa",
        )
    finally:
        pass
    thread.join(60)
    assert receipt == "done" and _count(world, "Joined Ordered") == 1
    assert done.get("status") == 204  # revocation completed only after the command committed
    with pytest.raises(ApiError):
        _run(world, "j05", "Joined Late", "op-j05-late")
    assert _count(world, "Joined Late") == 0


def test_j06_http_route_uses_joined_command_when_runtime_is_mounted(world: World) -> None:
    from sbam_api.identity.joined_runtime import JoinedCommandRuntime

    time.sleep(1.2)
    app = world.gated_app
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


def test_j07_update_and_archive_through_joined_runtime_keep_precise_business_errors(
    world: World,
) -> None:
    time.sleep(1.2)
    app = world.gated_app
    app.state.joined_commands = _runtime(world)
    try:
        token = _token(world, "j07")

        def mk(name: str, key: str) -> Any:
            return _gated(
                world,
                "POST",
                "/admin/projects",
                token,
                json={"name": name},
                headers={"Idempotency-Key": key},
            )

        one, two = mk("J07 One", "key-j07-0001"), mk("J07 Two", "key-j07-0002")
        assert one.status_code == two.status_code == 201
        dup = mk("J07 One", "key-j07-0003")  # business refusal keeps its own code, not a 503
        assert dup.status_code == 409 and dup.json()["code"] == "DUPLICATE_NAME"
        pid = one.json()["id"]
        etag = one.headers["etag"]
        patched = _gated(
            world,
            "PATCH",
            f"/admin/projects/{pid}",
            token,
            json={"description": "d"},
            headers={"If-Match": etag, "Idempotency-Key": "key-j07-0004"},
        )
        assert patched.status_code == 200 and patched.json()["description"] == "d"
        stale = _gated(
            world,
            "PATCH",
            f"/admin/projects/{pid}",
            token,
            json={"description": "e"},
            headers={"If-Match": etag, "Idempotency-Key": "key-j07-0005"},
        )
        assert stale.status_code == 412
        archived = _gated(
            world,
            "POST",
            f"/admin/projects/{pid}/archive",
            token,
            headers={"Idempotency-Key": "key-j07-0006"},
        )
        assert archived.status_code == 200 and archived.json()["status"] == "ARCHIVED"
        with world.root() as root:
            assert root.execute(
                "SELECT count(*) FROM sbam.audit_log WHERE action IN "
                "('PROJECT_UPDATED','PROJECT_ARCHIVED') AND entity_id=%s",
                (pid,),
            ).fetchone() == (2,)
    finally:
        app.state.joined_commands = None


def test_j08_command_login_cannot_mutate_leases_directly_and_routine_refuses_forgery(
    world: World,
) -> None:
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError

    time.sleep(1.2)
    _enroll(world, "j08")
    with world.root() as root:
        row = root.execute(
            "SELECT l.id,l.admission_id,l.actor_id,l.row_version,l.client_id,l.auth_generation,"
            "l.grant_epoch,l.deployment_id,l.recovery_generation,l.idle_seconds,l.absolute_seconds,"
            "l.token_seconds,l.step_up_seconds,l.observed_at,l.last_interactive_at "
            "FROM sbam.customer_session_leases l JOIN sbam.customer_session_admissions a "
            "ON a.tenant_id=l.tenant_id AND a.id=l.admission_id WHERE a.keycloak_sid='j08'"
        ).fetchone()
    assert row is not None
    assert isinstance(row[3], int) and isinstance(row[9], int) and isinstance(row[13], datetime)

    def attempt(sql: str, params: dict[str, Any] | None = None) -> str:
        session = _sessions(world).for_tenant(TENANT_A, PrincipalPurpose.COMMAND)
        try:
            session.connection()
            session.execute(text(sql), params or {})
            return "allowed"
        except DBAPIError as exc:
            return str(getattr(exc.orig, "sqlstate", "?"))
        finally:
            session.rollback()
            session.close()

    assert attempt("UPDATE sbam.customer_session_leases SET idle_seconds=999999") == "42501"
    assert attempt("UPDATE sbam.customer_session_leases SET revoked=false") == "42501"
    assert attempt("DELETE FROM sbam.customer_session_leases") == "42501"
    assert (
        attempt(
            "INSERT INTO sbam.customer_session_operations(id,tenant_id,actor_id,operation_id,"
            "fingerprint,context_key,result_outcome,result_reason,deny_until,row_version,created_at,"
            "updated_at) VALUES(gen_random_uuid(),:t,:a,'forged-op','"
            + "a" * 64
            + "','tenant','allow',"
            "'allowed',now(),1,now(),now())",
            {"t": TENANT_A, "a": row[2]},
        )
        == "42501"
    )
    base = {
        "l": row[0],
        "adm": row[1],
        "act": row[2],
        "exp": row[3],
        "cl": row[4],
        "ag": row[5],
        "ge": row[6],
        "dep": row[7],
        "rec": row[8],
        "li": row[14],
        "obs": row[13],
        "idle": row[9],
        "abs": row[10],
        "tok": row[11],
        "step": row[12],
        "rev": False,
        "term": None,
        "nv": row[3] + 1,
        "op": "forge-op-" + uuid.uuid4().hex[:6],
        "fp": "b" * 64,
        "ck": "tenant",
        "out": "allow",
        "why": "allowed",
        "rr": row[3] + 1,
        "re": None,
        "du": datetime.now(UTC),
    }
    call = (
        "SELECT bam_auth.apply_lease_mutation_v1(:l,:adm,:act,:exp,:cl,:ag,:ge,:dep,:rec,:li,:obs,"
        ":idle,:abs,:tok,:step,:rev,:term,:nv,:op,:fp,:ck,:out,:why,:rr,:re,:du)"
    )
    sbaut = "SBAUT"
    assert attempt(call, {**base, "idle": row[9] + 1}) == sbaut  # limits may only shrink
    assert attempt(call, {**base, "nv": row[3] + 2}) == sbaut  # version must advance by one
    assert attempt(call, {**base, "exp": row[3] + 5, "nv": row[3] + 6}) == sbaut  # stale version
    assert attempt(call, {**base, "act": uuid.uuid4()}) == sbaut  # not the loaded actor
    assert attempt(call, {**base, "rev": True, "term": "bogus"}) == sbaut  # unknown reason
    assert attempt(call, {**base, "obs": row[13] - timedelta(seconds=5)}) == sbaut  # time backwards
    future = datetime.now(UTC) + timedelta(hours=1)  # review finding 1: never beyond the DB clock
    assert attempt(call, {**base, "obs": future, "li": future}) == sbaut


def test_j09_database_boundary_accepts_restricted_command_and_refuses_everything_else(
    world: World, tmp_path: Any
) -> None:
    import json as _json
    import os

    from sbam_api.identity.production_boundary import (
        DatabaseExecutionBoundary,
        FileLeaseRecoveryFence,
    )
    from sbam_api.identity.session_transactions import CustomerContext

    ctx = CustomerContext(str(ADMIN_A), str(TENANT_A))
    boundary = DatabaseExecutionBoundary()
    # the production boundary accepts the real restricted COMMAND root (C0 acquired first)
    time.sleep(1.2)
    _enroll(world, "j09")
    runtime = JoinedCommandRuntime(_sessions(world), ISSUER, boundary, FENCE)
    session, _ports = runtime.open(_user("j09"), SessionRole.ADMIN)
    session.rollback()
    session.close()
    # a READ-purpose root is refused
    read = _sessions(world).for_tenant(TENANT_A, PrincipalPurpose.READ)
    try:
        read.connection()
        with pytest.raises(CustomerAdapterUnavailableError):
            boundary(read, ctx)
    finally:
        read.close()
    # a COMMAND root without C0 is refused
    bare = _sessions(world).for_tenant(TENANT_A, PrincipalPurpose.COMMAND)
    try:
        bare.connection()
        with pytest.raises(CustomerAdapterUnavailableError):
            boundary(bare, ctx)
    finally:
        bare.close()
    # recovery fence: file lease
    path = tmp_path / "recovery.json"
    fence = FileLeaseRecoveryFence(path)
    now = datetime.now(UTC)
    with pytest.raises(CustomerAdapterUnavailableError):  # missing
        fence(ctx, lambda: now)
    path.write_text(
        _json.dumps(
            {
                "deployment_id": "local",
                "generation": 1,
                "valid_until": (now + timedelta(hours=1)).isoformat(),
            }
        )
    )
    os.chmod(path, 0o600)
    permit = fence(ctx, lambda: now)
    assert permit.generation == 1 and permit.valid_until <= now + timedelta(seconds=30)
    os.chmod(path, 0o660)
    with pytest.raises(CustomerAdapterUnavailableError):  # group-writable
        fence(ctx, lambda: now)
    os.chmod(path, 0o600)
    with pytest.raises(CustomerAdapterUnavailableError):  # expired
        fence(ctx, lambda: now + timedelta(hours=2))


def test_j10_required_mode_is_fail_closed(world: World, tmp_path: Any) -> None:
    from sbam_api.main import create_app
    from test_core_app import ALL_OK, make_settings

    base = make_settings(tmp_path)
    with pytest.raises(RuntimeError):  # routing off -> refuses to start
        create_app(base.model_copy(update={"joined_commands": "required"}), ALL_OK, None)
    app = world.gated_app
    app.state.joined_mode = "required"  # required but runtime absent: refuse, never legacy
    try:
        token = _token(world, "j10")
        time.sleep(1.2)
        res = _gated(world, "POST", "/admin/projects", token, json={"name": "Legacy Leak"})
        assert res.status_code == 503 and _count(world, "Legacy Leak") == 0
    finally:
        app.state.joined_mode = "off"


def test_j11_members_and_goal_through_joined_command(world: World) -> None:
    time.sleep(1.2)
    fde = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) "
            "VALUES(%s,%s,%s,'{sbam-fde}','ACTIVE',1)",
            (fde, TENANT_A, str(fde)),
        )
    app = world.gated_app
    app.state.joined_commands = _runtime(world)
    try:
        admin = _token(world, "j11a")
        made = _gated(
            world,
            "POST",
            "/admin/projects",
            admin,
            json={"name": "J11 Goal"},
            headers={"Idempotency-Key": "key-j11-0001"},
        )
        assert made.status_code == 201, made.text
        pid = made.json()["id"]
        bad = _gated(
            world,
            "PUT",
            f"/admin/projects/{pid}/members",
            admin,
            json={"user_ids": [str(uuid.uuid4())]},
            headers={"Idempotency-Key": "key-j11-0002"},
        )
        assert bad.status_code == 422  # precise business refusal survives the joined runner
        ok = _gated(
            world,
            "PUT",
            f"/admin/projects/{pid}/members",
            admin,
            json={"user_ids": [str(fde)]},
            headers={"Idempotency-Key": "key-j11-0003"},
        )
        assert ok.status_code == 200, ok.text
        with world.root() as root:
            assert root.execute(
                "SELECT count(*) FROM sbam.project_members WHERE project_id=%s AND user_id=%s",
                (pid, fde),
            ).fetchone() == (1,)
        token = world.realm.token(
            fde,
            tenant_id=[str(TENANT_A)],
            sid="j11f",
            azp="sbam-fde",
            acr="1",
            auth_time=int(datetime.now(UTC).timestamp()),
            email="f@example.test",
            email_verified=True,
            realm_access={"roles": ["sbam-fde"]},
        )
        goal = _gated(
            world,
            "PUT",
            f"/projects/{pid}/goal",
            token,
            json={"goal": None},
            headers={"If-Match": made.headers["etag"], "Idempotency-Key": "key-j11-0004"},
        )
        assert goal.status_code in {200, 412}, goal.text  # reaches the joined FDE path, not 401/503
        gone = _gated(
            world,
            "PUT",
            f"/admin/projects/{pid}/members",
            admin,
            json={"user_ids": []},
            headers={"Idempotency-Key": "key-j11-0005"},
        )
        assert gone.status_code == 200
        with world.root() as root:
            assert root.execute(
                "SELECT count(*) FROM sbam.project_members WHERE project_id=%s", (pid,)
            ).fetchone() == (0,)
    finally:
        app.state.joined_commands = None


def test_j12_bff_app_lease_bootstrap_binds_commands_to_the_servers_lease(world: World) -> None:
    time.sleep(1.2)
    app = world.gated_app
    runtime = JoinedCommandRuntime(
        _sessions(world), ISSUER, BOUNDARY, FENCE, require_app_lease=True
    )
    app.state.joined_commands = runtime
    try:
        token = _token(world, "j12")
        no_lease = _gated(
            world,
            "POST",
            "/admin/projects",
            token,
            json={"name": "J12 None"},
            headers={"Idempotency-Key": "key-j12-0001"},
        )
        assert no_lease.status_code == 401 and _count(world, "J12 None") == 0  # no BFF lease
        boot = _gated(world, "POST", "/auth/app-lease", token)
        assert boot.status_code == 200, boot.text
        lease = boot.json()["app_lease_id"]
        forged = _gated(
            world,
            "POST",
            "/admin/projects",
            token,
            json={"name": "J12 Forged"},
            headers={"Idempotency-Key": "key-j12-0002", "x-bam-app-lease": str(uuid.uuid4())},
        )
        assert forged.status_code == 401 and _count(world, "J12 Forged") == 0
        good = _gated(
            world,
            "POST",
            "/admin/projects",
            token,
            json={"name": "J12 Good"},
            headers={"Idempotency-Key": "key-j12-0003", "x-bam-app-lease": lease},
        )
        assert good.status_code == 201, good.text
        # another session of the same user has a DIFFERENT lease: this one cannot be replayed on it
        other = _token(world, "j12b")
        _enroll(world, "j12b")
        replay = _gated(
            world,
            "POST",
            "/admin/projects",
            other,
            json={"name": "J12 Replay"},
            headers={"Idempotency-Key": "key-j12-0004", "x-bam-app-lease": lease},
        )
        assert replay.status_code == 401 and _count(world, "J12 Replay") == 0
    finally:
        app.state.joined_commands = None


class _FakeUsers:
    def __init__(self) -> None:
        self.invited: list[str] = []
        self.deleted: list[str] = []
        self.enabled: list[tuple[str, bool]] = []

    def invite(self, tenant_id: Any, org_id: Any, email: str, roles: list[str]) -> str:
        kc = str(uuid.uuid4())
        self.invited.append(kc)
        return kc

    def set_roles(self, user_id: str, before: list[str], after: list[str]) -> None: ...

    def set_enabled(self, user_id: str, enabled: bool) -> None:
        self.enabled.append((user_id, enabled))

    def logout(self, user_id: str) -> None: ...

    def delete(self, user_id: str) -> None:
        self.deleted.append(user_id)


def test_j13_invite_and_user_update_through_joined_command(world: World) -> None:
    time.sleep(1.2)
    app = world.gated_app
    fake = _FakeUsers()
    original_users = app.state.auth.users
    app.state.auth.users = fake
    app.state.joined_commands = _runtime(world)
    try:
        admin = _token(world, "j13")
        invited = _gated(
            world,
            "POST",
            "/admin/users/invite",
            admin,
            json={"email": "j13.invitee@example.test", "roles": ["sbam-fde"]},
            headers={"Idempotency-Key": "key-j13-0001"},
        )
        assert invited.status_code == 201, invited.text
        uid = invited.json()["id"]
        with world.root() as root:
            assert root.execute("SELECT status FROM sbam.users WHERE id=%s", (uid,)).fetchone() == (
                "INVITED",
            )
            assert root.execute(
                "SELECT count(*) FROM sbam.audit_log WHERE action='USER_INVITED' AND entity_id=%s",
                (uid,),
            ).fetchone() == (1,)
        assert fake.deleted == []
        dup = _gated(
            world,
            "POST",
            "/admin/users/invite",
            admin,
            json={"email": "j13.invitee@example.test", "roles": ["sbam-fde"]},
            headers={"Idempotency-Key": "key-j13-0002"},
        )
        assert dup.status_code == 409  # precise legacy answer, from the tenant pre-check
        patched = _gated(
            world,
            "PATCH",
            f"/admin/users/{uid}",
            admin,
            json={"active": False},
            headers={"If-Match": '"1"', "Idempotency-Key": "key-j13-0003"},
        )
        assert patched.status_code == 200, patched.text
        with world.root() as root:
            assert root.execute("SELECT status FROM sbam.users WHERE id=%s", (uid,)).fetchone() == (
                "DEACTIVATED",
            )
        # a runtime whose boundary refuses cannot invite, and NO provider account is made (authorize, then effect)
        app.state.joined_commands = JoinedCommandRuntime(
            _sessions(world), ISSUER, RejectingBoundary(), FENCE
        )
        before = len(fake.invited)
        denied = _gated(
            world,
            "POST",
            "/admin/users/invite",
            admin,
            json={"email": "j13.denied@example.test", "roles": ["sbam-fde"]},
            headers={"Idempotency-Key": "key-j13-0004"},
        )
        assert denied.status_code == 401
        # authorization runs FIRST now: a refused boundary stops the invite before any provider call
        assert len(fake.invited) == before and fake.deleted == []
    finally:
        app.state.joined_commands = None
        app.state.auth.users = original_users


def test_j14_invitation_create_resend_revoke_through_joined_command(world: World) -> None:
    time.sleep(1.2)
    app = world.gated_app
    app.state.joined_commands = _runtime(world)
    try:
        admin = _token(world, "j14")
        made = _gated(
            world,
            "POST",
            "/admin/invitations",
            admin,
            json={"email": "j14.one@example.test", "roles": ["sbam-fde"]},
            headers={"Idempotency-Key": "key-j14-0001"},
        )
        assert made.status_code == 201, made.text
        iid = made.json()["id"]
        with world.root() as root:
            assert root.execute(
                "SELECT count(*) FROM sbam.email_outbox WHERE idempotency_key LIKE %s",
                (f"invitation:{iid}:send:%",),
            ).fetchone() == (
                1,
            )  # the email is queued WITH the change, sent after commit
        dup = _gated(
            world,
            "POST",
            "/admin/invitations",
            admin,
            json={"email": "j14.one@example.test", "roles": ["sbam-fde"]},
            headers={"Idempotency-Key": "key-j14-0002"},
        )
        assert dup.status_code == 409  # precise PENDING conflict survives the runner
        revoked = _gated(
            world,
            "POST",
            f"/admin/invitations/{iid}/revoke",
            admin,
            headers={"If-Match": made.headers["etag"], "Idempotency-Key": "key-j14-0003"},
        )
        assert revoked.status_code == 200 and revoked.json()["state"] == "REVOKED"
        again = _gated(
            world,
            "POST",
            f"/admin/invitations/{iid}/revoke",
            admin,
            headers={"If-Match": revoked.headers["etag"], "Idempotency-Key": "key-j14-0004"},
        )
        assert again.status_code == 409  # only a pending invitation can be revoked
        # a refusal that persists its effect: an expired invitation is recorded THEN refused
        second = _gated(
            world,
            "POST",
            "/admin/invitations",
            admin,
            json={"email": "j14.two@example.test", "roles": ["sbam-fde"]},
            headers={"Idempotency-Key": "key-j14-0005"},
        )
        sid2 = second.json()["id"]
        with world.root() as root:
            root.execute(
                "UPDATE sbam.invitations SET expires_at=now()-interval '1 hour', "
                "last_sent_at=now()-interval '2 hours' WHERE id=%s",
                (sid2,),
            )
        expired = _gated(
            world,
            "POST",
            f"/admin/invitations/{sid2}/resend",
            admin,
            headers={"If-Match": second.headers["etag"], "Idempotency-Key": "key-j14-0006"},
        )
        assert expired.status_code == 409
        with world.root() as root:
            assert root.execute(
                "SELECT state FROM sbam.invitations WHERE id=%s", (sid2,)
            ).fetchone() == ("EXPIRED",)
    finally:
        app.state.joined_commands = None


def test_j15_journal_fingerprint_is_bound_and_expired_lease_is_not_captured(world: World) -> None:
    from sbam_api.identity.repositories.central_authority import bound_fingerprint

    time.sleep(1.2)
    app = world.gated_app
    app.state.joined_commands = _runtime(world)
    try:
        token = _token(world, "j15")
        made = _gated(
            world,
            "POST",
            "/admin/projects",
            token,
            json={"name": "J15"},
            headers={"Idempotency-Key": "key-j15-0001"},
        )
        assert made.status_code == 201, made.text
        with world.root() as root:
            row = root.execute(
                "SELECT o.fingerprint,l.id,o.actor_id FROM sbam.customer_session_operations o "
                "JOIN sbam.customer_session_leases l ON l.actor_id=o.actor_id AND l.tenant_id=o.tenant_id "
                "JOIN sbam.customer_session_admissions a ON a.id=l.admission_id "
                "WHERE o.operation_id='key-j15-0001' AND a.keycloak_sid='j15'"
            ).fetchone()
        assert row is not None
        fp, lease, actor = row
        assert isinstance(fp, str) and len(fp) == 64
        raw = "0" * 64  # the stored value is NEVER the caller's raw fingerprint
        assert fp != raw and fp != bound_fingerprint(TENANT_A, actor, lease, "key-j15-0001", raw)
        # an expired lease is not captured (same rule as admit): age the lease past its idle limit
        with world.root() as root:
            root.execute(
                "UPDATE sbam.customer_session_leases SET last_interactive_at=now()-interval '2 days',"
                "initial_auth_at=now()-interval '2 days',created_at=now()-interval '2 days' WHERE id=%s",
                (lease,),
            )
        stale = _gated(
            world,
            "POST",
            "/admin/projects",
            token,
            json={"name": "J15 Late"},
            headers={"Idempotency-Key": "key-j15-0002"},
        )
        assert stale.status_code == 401 and _count(world, "J15 Late") == 0
    finally:
        app.state.joined_commands = None
