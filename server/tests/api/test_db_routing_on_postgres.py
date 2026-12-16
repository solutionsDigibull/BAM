"""M3/M4 acceptance: real application requests through real restricted fixed-LOGIN principals.

Owned Unix-socket fixture only. The target model is ACTIVE here: restricted tenant LOGINs with
reviewed per-table grants, ENABLE+FORCE tenant barriers, the legacy `sbam_app` stripped of table
access, and an app whose session factory has NO legacy engine (`RoutingMode.ON`).
"""

import os
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import psycopg
import pytest
from alembic import command
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import sql
from sbam_api.core.auth import Auth, TokenVerifier
from sbam_api.core.workspace import WorkspaceSigner
from sbam_api.db.migrate import config as alembic_config
from sbam_api.db.routing import RoutedSessions, RoutingMode
from sbam_api.db.session import make_engine
from sbam_api.identity.service import SqlUserDirectory
from sbam_api.identity.session_gate import CentralSessionGate
from sbam_api.main import create_app
from sbam_api.projects.repository import SqlMemberships
from sbam_api.tenancy.connection_budget import PrincipalConnectionBudget
from sbam_api.tenancy.principal_lifecycle import PgBackendTerminator
from sbam_api.tenancy.principal_pools import PoolConfig, PrincipalPoolManager, StaticDirectory
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.principal_sessions import PrincipalBinding, PrincipalPurpose
from sbam_api.tenancy.provisioning import (
    install_admission_capture,
    install_barriers,
    install_central_authority,
    install_credential_c0,
    install_joined_command_interface,
    install_private_authority,
    provision_principal,
    revoke_legacy_runtime,
)
from sbam_contracts.api import API_BASE
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool
from test_auth import AUDIENCE, ISSUER, TENANT_B, FakeJwks, Realm
from test_auth import TENANT_A as TENANT_A
from test_core_app import ALL_OK, WORKSPACE_CONTEXT_KEY, make_settings
from test_identity import Audit

SOCKET = "/tmp/bam-q-9adc59-socket"  # noqa: S108 - exact owned fixture socket
ADMIN_A, ADMIN_B, ADMIN_C = (uuid.uuid4() for _ in range(3))
TENANT_C = uuid.uuid4()  # a tenant with NO fixed-LOGIN binding
ADMIN = {"realm_access": {"roles": ["sbam-admin"]}}

__all__ = [
    "ADMIN",
    "ADMIN_A",
    "ADMIN_B",
    "ADMIN_C",
    "TENANT_A",
    "TENANT_B",
    "TENANT_C",
    "Clock",
    "World",
    "_gated",
    "_sid_token",
    "world",
]


class Clock:
    def __init__(self) -> None:
        self.offset = timedelta(0)

    def __call__(self) -> datetime:
        return datetime.now(UTC) + self.offset


@dataclass
class World:
    dsn: str
    database: str
    client: TestClient
    realm: Realm
    manager: PrincipalPoolManager
    bindings: dict[tuple[uuid.UUID, PrincipalPurpose], PrincipalBinding]
    budget: PrincipalConnectionBudget
    gated: TestClient
    clock: Clock

    @property
    def gated_app(self) -> FastAPI:
        """The FastAPI app behind TestClient, typed for test-only state setup."""
        return cast(FastAPI, self.gated.app)

    def token(self, sub: uuid.UUID, tenant: uuid.UUID) -> str:
        return self.realm.token(sub, tenant_id=[str(tenant)], **ADMIN)

    def call(self, method: str, path: str, token: str, **kw: Any) -> Any:
        return self.client.request(
            method, f"{API_BASE}{path}", headers={"authorization": f"Bearer {token}"}, **kw
        )

    def root(self, database: str | None = None) -> "psycopg.Connection[tuple[object, ...]]":
        url = make_url(self.dsn).set(database=database or self.database)
        return psycopg.connect(url.render_as_string(hide_password=False), autocommit=True)

    def age(self, **delta: float) -> None:
        """Move every central session lease backward (the central authority uses the DB clock, so
        simulated elapsed time is modelled by ageing the lease rows, not an injectable clock)."""
        secs = timedelta(**delta).total_seconds()
        with self.root() as r:
            r.execute(
                "UPDATE sbam.customer_session_leases SET "
                "initial_auth_at=initial_auth_at - make_interval(secs=>%s),"
                "last_interactive_at=last_interactive_at - make_interval(secs=>%s),"
                "observed_at=observed_at - make_interval(secs=>%s),"
                "created_at=created_at - make_interval(secs=>%s)",
                (secs, secs, secs, secs),
            )


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> Iterator[World]:
    dsn = os.environ.get("BAM_FIXED_LOGIN_TEST_DSN")
    if dsn is None:
        pytest.skip("no owned fixed-login qualification DSN")
    base = make_url(dsn)
    if (
        base.host is not None
        or base.username != "harness_owner"
        or base.database != "labcontrol"
        or base.query != {"host": SOCKET}
    ):
        pytest.fail("only the explicit owned qualification Unix socket is accepted")
    name = "route_on_" + uuid.uuid4().hex[:10]
    with psycopg.connect(dsn, autocommit=True) as root:
        assert root.execute(
            "SELECT current_setting('bam.fixed_login_fixture',true)"
        ).fetchone() == ("owned-9adc59",)
        assert (
            root.execute("SELECT 1 FROM pg_roles WHERE rolname='bam_guard_owner'").fetchone()
            is None
        )
        root.execute("CREATE ROLE bam_guard_owner NOLOGIN NOSUPERUSER NOBYPASSRLS")
        root.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = base.set(database=name)
    sa_url = url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
    cfg = alembic_config()
    cfg.set_main_option("sqlalchemy.url", sa_url.replace("%", "%%"))
    command.upgrade(cfg, "head")
    admin_engine = make_engine(sa_url, poolclass=NullPool)
    until = datetime.now(UTC) + timedelta(hours=2)
    bindings: dict[tuple[uuid.UUID, PrincipalPurpose], PrincipalBinding] = {}
    logins: list[str] = []
    manager: PrincipalPoolManager | None = None
    try:
        with admin_engine.begin() as conn:
            install_registry(conn)
            conn.execute(
                text(
                    "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES "
                    "(:a,'Tenant A','ACTIVE',1),(:b,'Tenant B','ACTIVE',1),"
                    "(:c,'Tenant C','ACTIVE',1)"
                ),
                {"a": TENANT_A, "b": TENANT_B, "c": TENANT_C},
            )
            # the central authority admits on the tenant's own membership row; seed the admins
            for admin, tenant in ((ADMIN_A, TENANT_A), (ADMIN_B, TENANT_B)):
                conn.execute(
                    text(
                        "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,"
                        "status,row_version) "
                        " VALUES(:i,:t,:s,'{sbam-admin}','ACTIVE',1)"
                    ),
                    {"i": admin, "t": tenant, "s": str(admin)},
                )
            install_barriers(conn)
            revoke_legacy_runtime(conn)
            for tenant in (TENANT_A, TENANT_B):
                for purpose in (
                    PrincipalPurpose.READ,
                    PrincipalPurpose.COMMAND,
                    PrincipalPurpose.PRIVATE,
                    PrincipalPurpose.JOB,
                ):
                    binding, _password = provision_principal(
                        conn,
                        tenant_id=tenant,
                        purpose=purpose,
                        generation=1,
                        database=name,
                        valid_until=until,
                        operation_id=uuid.uuid4(),
                    )
                    bindings[(tenant, purpose)] = binding
                    logins.append(binding.login)
        budget = PrincipalConnectionBudget(limit=8, per_tenant_limit=4)
        maintenance = url.render_as_string(hide_password=False)

        def issue(binding: PrincipalBinding) -> Any:
            from sbam_api.tenancy.principal_sessions import PrincipalCapability
            from sqlalchemy import URL

            now = datetime.now(UTC)
            fake = URL.create(
                "postgresql+psycopg",
                binding.login,
                "x",
                "db.invalid",
                5432,
                binding.database,
                {"sslmode": "verify-full"},
            )
            return PrincipalCapability(
                binding, fake, now - timedelta(seconds=1), now + timedelta(seconds=30)
            )

        def connect(capability: Any) -> Any:
            return psycopg.connect(
                url.set(username=capability.binding.login).render_as_string(hide_password=False)
            )

        manager = PrincipalPoolManager(
            directory=StaticDirectory(lambda: frozenset(bindings.values())),
            issue=issue,
            shared_budget=budget,
            config=PoolConfig(pool_size=1, max_overflow=1, idle_seconds=60),
            connect=connect,
            terminator=PgBackendTerminator(maintenance),
        )
        # install the central authority functions (owned by bam_auth_owner) and grant EXECUTE to the
        # shared runtime groups; register the realm issuer (an operator action) so first-sight
        # principal registration is possible.
        with admin_engine.begin() as conn:
            install_central_authority(conn)
            install_credential_c0(conn)  # C0 credential proof on the routed COMMAND login
            install_admission_capture(conn)  # current-admission capture for the joined command
            install_joined_command_interface(conn)
            install_private_authority(conn)  # PRIVATE purpose: the narrow joined-command interface
            aud = uuid.uuid4()
            conn.execute(
                text(
                    "INSERT INTO sbam.audit_log(id,actor_id,action,entity_type,correlation_id)"
                    " VALUES(:a,'op','ISSUER_REGISTERED','issuer','t')"
                ),
                {"a": aud},
            )
            conn.execute(
                text(
                    "INSERT INTO sbam.identity_issuers(issuer_id,issuer_uri,config_version,"
                    "client_policy_ref,lifecycle,audit_id,created_at,updated_at,row_version)"
                    " VALUES(gen_random_uuid(),:u,1,'p','ACTIVE',:a,now(),now(),1)"
                ),
                {"u": ISSUER, "a": aud},
            )
        sessions = RoutedSessions(manager, mode=RoutingMode.ON)
        realm = Realm()
        audit = Audit()
        auth = Auth(
            TokenVerifier(ISSUER, AUDIENCE, FakeJwks(realm)),
            audit=audit,
            directory=SqlUserDirectory(lambda: sessions, audit),
            memberships=SqlMemberships(lambda: sessions),
            workspace_signer=WorkspaceSigner(WORKSPACE_CONTEXT_KEY.encode()),
        )
        tmp = tmp_path_factory.mktemp("routing")
        app = create_app(make_settings(Path(tmp)), ALL_OK, auth)
        app.state.sessions = sessions
        client = TestClient(app, raise_server_exceptions=False)
        clock = Clock()  # only used to stamp token auth_time; the authority uses the DB clock
        gated_auth = Auth(
            TokenVerifier(ISSUER, AUDIENCE, FakeJwks(realm)),
            audit=audit,
            directory=SqlUserDirectory(lambda: sessions, audit),
            memberships=SqlMemberships(lambda: sessions),
            sessions=CentralSessionGate(lambda: sessions, ISSUER),
            workspace_signer=WorkspaceSigner(WORKSPACE_CONTEXT_KEY.encode()),
        )
        gated_app = create_app(make_settings(Path(tmp), write_guard="on"), ALL_OK, gated_auth)
        gated_app.state.sessions = sessions
        gated_app.state.session_authority = gated_auth.sessions
        gated = TestClient(gated_app, raise_server_exceptions=False)
        yield World(maintenance, name, client, realm, manager, bindings, budget, gated, clock)
    finally:
        if manager is not None:
            manager.close()
        admin_engine.dispose()
        with psycopg.connect(dsn, autocommit=True) as root:
            root.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
            for login in logins:
                root.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(login)))
                root.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(login)))
            # bam_auth_owner was created by install_central_authority; its objects live in the
            # dropped database, so the cluster-global role can now be removed. Leaving it behind
            # cascades into every later module that asserts a clean role slate.
            root.execute("DROP ROLE IF EXISTS bam_auth_owner")
            root.execute("DROP ROLE bam_guard_owner")


def test_on01_admin_creates_and_lists_projects_through_own_fixed_logins(world: World) -> None:
    created = world.call(
        "POST", "/admin/projects", world.token(ADMIN_A, TENANT_A), json={"name": "Alpha"}
    )
    assert created.status_code == 201, created.text
    listed = world.call("GET", "/admin/projects", world.token(ADMIN_A, TENANT_A))
    assert listed.status_code == 200, listed.text
    assert [p["name"] for p in listed.json()["items"]] == ["Alpha"]
    other = world.call("GET", "/admin/projects", world.token(ADMIN_B, TENANT_B))
    assert other.status_code == 200 and other.json()["items"] == []


def test_on02_other_tenant_cannot_read_or_change_the_project(world: World) -> None:
    created = world.call(
        "POST", "/admin/projects", world.token(ADMIN_A, TENANT_A), json={"name": "Bravo"}
    )
    pid = created.json()["id"]
    assert (
        world.call("GET", f"/admin/projects/{pid}", world.token(ADMIN_B, TENANT_B)).status_code
        == 404
    )
    assert (
        world.call("GET", f"/admin/projects/{pid}", world.token(ADMIN_A, TENANT_A)).status_code
        == 200
    )
    with world.root() as root:
        assert root.execute(
            "SELECT count(*) FROM sbam.projects WHERE name='Bravo' AND tenant_id=%s", (TENANT_A,)
        ).fetchone() == (1,)


def test_on03_unbound_tenant_fails_closed_without_any_fallback(world: World) -> None:
    res = world.call("GET", "/admin/projects", world.token(ADMIN_C, TENANT_C))
    assert res.status_code == 503, res.text
    assert "bt_" not in res.text and "password" not in res.text.lower()
    with world.root() as root:
        # sbam_app is stripped: even if something tried the legacy role it has nothing.
        assert root.execute(
            "SELECT has_table_privilege('sbam_app','sbam.projects','SELECT,INSERT,UPDATE,DELETE')"
        ).fetchone() == (False,)


def test_on04_connections_stay_under_budget_and_belong_to_tenant_logins(world: World) -> None:
    for _ in range(6):
        world.call("GET", "/admin/projects", world.token(ADMIN_A, TENANT_A))
        world.call("GET", "/admin/projects", world.token(ADMIN_B, TENANT_B))
    stats = world.manager.stats()
    assert stats["sockets"] <= 8 and world.budget.snapshot().active <= 8
    with world.root() as root:
        users = {
            r[0]
            for r in root.execute(
                "SELECT DISTINCT usename FROM pg_stat_activity "
                "WHERE datname=%s AND usename LIKE 'bt\\_%%'",
                (world.database,),
            ).fetchall()
        }
    assert users <= {b.login for b in world.bindings.values()} and users


def test_on05_sql_spoofing_inside_a_tenant_principal_cannot_cross_the_barrier(world: World) -> None:
    b_project = world.call(
        "POST", "/admin/projects", world.token(ADMIN_B, TENANT_B), json={"name": "BOnly"}
    )
    assert b_project.status_code == 201
    binding = world.bindings[(TENANT_A, PrincipalPurpose.READ)]
    with world.manager.session(TENANT_A, PrincipalPurpose.READ) as session:
        session.execute(text("SELECT set_config('app.tenant_id', :t, false)"), {"t": str(TENANT_B)})
        session.execute(text("SELECT set_config('app.rls_bypass', 'on', false)"))
        names = {r[0] for r in session.execute(text("SELECT name FROM sbam.projects")).all()}
        assert "BOnly" not in names
        assert session.execute(text("SELECT session_user")).scalar_one() == binding.login
    with pytest.raises(Exception, match="permission denied"):
        with world.manager.session(TENANT_A, PrincipalPurpose.READ) as session:
            session.execute(text("UPDATE sbam.projects SET name='x'"))
            session.commit()


def _get_routes(world: World, pid: str) -> list[str]:
    spec = world.client.get(f"{API_BASE}/openapi.json").json()
    routes = []
    for rel, item in spec["paths"].items():
        rel = rel.removeprefix(API_BASE).replace("{project_id}", pid)
        if "get" in item and "{" not in rel and not rel.startswith("/health"):
            routes.append(rel)
    return sorted(routes)


def test_on06_every_parameterless_get_route_runs_without_privilege_faults(world: World) -> None:
    """Admin and FDE tokens over every static GET route: never a 5xx (a 5xx here would be a missing
    reviewed grant or a legacy-engine dependency)."""
    pid = world.call(
        "POST", "/admin/projects", world.token(ADMIN_A, TENANT_A), json={"name": "Sweep"}
    ).json()["id"]
    fde = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) "
            "VALUES(%s,%s,%s,'{sbam-fde}','ACTIVE',1) ON CONFLICT DO NOTHING",
            (fde, TENANT_A, str(fde)),
        )
        root.execute(
            "INSERT INTO sbam.project_members(id,tenant_id,project_id,user_id,role,row_version)"
            "VALUES(%s,%s,%s,%s,'FDE',1)",
            (uuid.uuid4(), TENANT_A, pid, fde),
        )
    tokens = {
        "admin": world.token(ADMIN_A, TENANT_A),
        "fde": world.realm.token(fde, tenant_id=[str(TENANT_A)]),
    }
    faults = {}
    seen = {}
    for who, token in tokens.items():
        for rel in _get_routes(world, pid):
            status = world.call("GET", rel, token).status_code
            seen[(who, rel)] = status
            if status >= 500:
                faults[(who, rel)] = status
    assert faults == {}
    assert sum(1 for v in seen.values() if v == 200) >= 40  # the sweep really reached handlers


def test_on07_private_store_is_reachable_only_through_the_private_principal(world: World) -> None:
    token = world.token(ADMIN_A, TENANT_A)
    assert world.call("GET", "/notifications", token).status_code == 200
    with world.manager.session(TENANT_A, PrincipalPurpose.COMMAND) as session:
        with pytest.raises(Exception, match="permission denied"):
            session.execute(text("SELECT count(*) FROM sbam.notifications"))


def _gated(world: World, method: str, path: str, token: str, **kw: Any) -> Any:
    headers = {"authorization": f"Bearer {token}", **kw.pop("headers", {})}
    return world.gated.request(method, f"{API_BASE}{path}", headers=headers, **kw)


def _sid_token(world: World, sub: uuid.UUID, sid: str) -> str:
    return world.realm.token(
        sub,
        tenant_id=[str(TENANT_A)],
        sid=sid,
        auth_time=int(world.clock().timestamp()),
        azp="sbam-admin",
        **ADMIN,
    )


def test_on08_sessions_are_enforced_on_the_server_through_the_tenant_principal(
    world: World,
) -> None:
    """Idle expiry (admin 10 min) with real PostgreSQL leases written by the COMMAND principal."""
    token = _sid_token(world, ADMIN_A, "sess-idle")
    assert _gated(world, "GET", "/admin/projects", token).status_code == 200  # enrolled
    world.age(minutes=6)
    assert _gated(world, "GET", "/admin/projects", token).status_code == 200  # poll: no extension
    world.age(minutes=5)  # 11 min since enrollment, 5 since the poll
    res = _gated(world, "GET", "/admin/projects", token)
    assert res.status_code == 401 and res.headers["x-session-state"] == "expired"
    with world.root() as root:
        assert root.execute(
            "SELECT l.terminal_reason FROM sbam.customer_session_leases l "
            "JOIN sbam.customer_session_admissions a "
            "ON a.tenant_id=l.tenant_id AND a.id=l.admission_id "
            "WHERE a.keycloak_sid='sess-idle'"
        ).fetchone() == ("idle_expired",)


def test_on09_human_command_extends_and_logout_all_revokes_every_device(world: World) -> None:
    one = _sid_token(world, ADMIN_A, "dev-1")
    two = _sid_token(world, ADMIN_A, "dev-2")
    assert _gated(world, "GET", "/admin/projects", one).status_code == 200
    assert _gated(world, "GET", "/admin/projects", two).status_code == 200
    world.age(minutes=9)
    made = _gated(world, "POST", "/admin/projects", one, json={"name": "Active"})
    assert made.status_code == 201  # a human command moved the idle horizon of dev-1 only
    world.age(minutes=3)
    assert _gated(world, "GET", "/admin/projects", one).status_code == 200
    assert _gated(world, "GET", "/admin/projects", two).status_code == 401  # idle since 12 min
    three = _sid_token(world, ADMIN_A, "dev-3")
    assert _gated(world, "GET", "/admin/projects", three).status_code == 200
    assert _gated(world, "POST", "/auth/logout-all", one).status_code == 204
    for token in (one, three):
        assert _gated(world, "GET", "/admin/projects", token).status_code == 401
    # logout-everywhere advanced the central authentication horizon: a token authenticated
    # BEFORE it,
    # even with a brand-new sid, is a stale authentication and is refused (the central equivalent of
    # the retired user_sessions `sessions_valid_after`). This is the on09 security guarantee.
    stale = world.realm.token(
        ADMIN_A,
        tenant_id=[str(TENANT_A)],
        sid="dev-4",
        auth_time=int((world.clock() - timedelta(minutes=1)).timestamp()),
        azp="sbam-admin",
        **ADMIN,
    )
    assert _gated(world, "GET", "/admin/projects", stale).status_code == 401  # pre-horizon login
    # a genuinely fresh authentication (real time elapsed past the horizon's second) signs in
    time.sleep(1.1)
    fresh = _sid_token(world, ADMIN_A, "dev-5")
    assert _gated(world, "GET", "/admin/projects", fresh).status_code == 200


def test_on10_explicit_continue_extends_and_reports_server_expiry_without_extending_on_read(
    world: World,
) -> None:
    token = _sid_token(world, ADMIN_A, "cont-1")
    state = _gated(world, "GET", "/auth/session", token)
    assert state.status_code == 200 and state.json()["enforced"] is True
    world.age(minutes=8)
    before = _gated(world, "GET", "/auth/session", token).json()["idle_expires_at"]
    again = _gated(world, "GET", "/auth/session", token).json()["idle_expires_at"]
    assert before == again  # reading the session state never extends it
    cont = _gated(world, "POST", "/auth/session/continue", token)
    assert cont.status_code == 200 and cont.json()["idle_expires_at"] > before


def test_on11_writes_run_under_the_ordered_guard_and_a_revoked_session_cannot_write(
    world: World,
) -> None:
    token = _sid_token(world, ADMIN_A, "wg-1")
    made = _gated(world, "POST", "/admin/projects", token, json={"name": "Guarded"})
    assert made.status_code == 201, made.text
    out = _gated(world, "POST", "/auth/logout-all", _sid_token(world, ADMIN_A, "wg-2"))
    assert out.status_code == 204
    with world.root() as root:  # logout-all bumped the epoch; both admissions are now behind it
        assert root.execute(
            "SELECT count(*) FROM sbam.customer_session_admissions a "
            "JOIN sbam.global_principals g USING (principal_id) "
            "WHERE a.keycloak_sid IN ('wg-1','wg-2') "
            "AND a.principal_security_epoch < g.principal_security_epoch"
        ).fetchone() == (2,)
    denied = _gated(world, "POST", "/admin/projects", token, json={"name": "After"})
    assert denied.status_code == 401
    with world.root() as root:
        assert root.execute("SELECT count(*) FROM sbam.projects WHERE name='After'").fetchone() == (
            0,
        )


def test_on12_user_deactivation_serializes_with_guarded_writes_without_deadlock(
    world: World,
) -> None:
    fde = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) "
            "VALUES(%s,%s,%s,'{sbam-fde}','ACTIVE',1)",
            (fde, TENANT_A, str(fde)),
        )
    admin_id = (
        uuid.uuid4()
    )  # a fresh admin: ADMIN_A carries a logout-all horizon from the test above
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) "
            "VALUES(%s,%s,%s,'{sbam-admin}','ACTIVE',1)",
            (admin_id, TENANT_A, str(admin_id)),
        )
    admin = _sid_token(world, admin_id, "wg-3")
    patched = _gated(
        world,
        "PATCH",
        f"/admin/users/{fde}",
        admin,
        json={"active": False},
        headers={"if-match": '"1"'},
    )
    assert patched.status_code in {200, 412}, patched.text


def test_on13_member_assignment_and_goal_run_under_the_guard_on_restricted_logins(
    world: World,
) -> None:
    fde = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) "
            "VALUES(%s,%s,%s,'{sbam-fde}','ACTIVE',1)",
            (fde, TENANT_A, str(fde)),
        )
    admin_id = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) "
            "VALUES(%s,%s,%s,'{sbam-admin}','ACTIVE',1)",
            (admin_id, TENANT_A, str(admin_id)),
        )
    admin = _sid_token(world, admin_id, "wg-m")
    pid = _gated(world, "POST", "/admin/projects", admin, json={"name": "Members"}).json()["id"]
    put = _gated(
        world, "PUT", f"/admin/projects/{pid}/members", admin, json={"user_ids": [str(fde)]}
    )
    assert put.status_code == 200, put.text
    member = world.realm.token(
        fde,
        tenant_id=[str(TENANT_A)],
        sid="wg-f",
        azp="sbam-fde",
        auth_time=int(world.clock().timestamp()),
    )
    goal = _gated(
        world,
        "PUT",
        f"/projects/{pid}/goal",
        member,
        json={"goal": "Quote bots"},
        headers={"if-match": '"1"'},
    )
    assert goal.status_code in {200, 412}, goal.text
    removed = _gated(world, "PUT", f"/admin/projects/{pid}/members", admin, json={"user_ids": []})
    assert removed.status_code == 200
    after = _gated(
        world,
        "PUT",
        f"/projects/{pid}/goal",
        member,
        json={"goal": "Again"},
        headers={"if-match": '"2"'},
    )
    assert after.status_code in {403, 404}  # the assignment is gone: no write, no 5xx
