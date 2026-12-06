# ruff: noqa: S106
"""M3/M4 acceptance for background jobs: every platform job through REAL restricted identities.

Owned Unix-socket fixture. Routing is ON (no legacy engine, no bypass identity): tenant-local jobs
run on each tenant's own JOB principal; the genuinely cross-tenant facts go through the reviewed
platform SQL routines using ONE dedicated platform-job LOGIN with EXECUTE on exactly those routines.
"""

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
from alembic import command
from psycopg import sql
from sbam_api.db.migrate import config as alembic_config
from sbam_api.db.platform_access import PlatformJobs, PlatformUnavailableError
from sbam_api.db.platform_jobs import run_per_tenant
from sbam_api.db.routing import RoutedSessions, RoutingMode
from sbam_api.db.session import make_engine
from sbam_api.tenancy.connection_budget import PrincipalConnectionBudget
from sbam_api.tenancy.principal_lifecycle import PgBackendTerminator
from sbam_api.tenancy.principal_pools import PoolConfig, PrincipalPoolManager, StaticDirectory
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.principal_sessions import PrincipalBinding, PrincipalPurpose
from sbam_api.tenancy.provisioning import (
    install_barriers,
    install_platform_interface,
    provision_principal,
    revoke_legacy_runtime,
)
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

SOCKET = "/tmp/bam-q-9adc59-socket"  # noqa: S108 - exact owned fixture socket
A, B = uuid.uuid4(), uuid.uuid4()
PROJECT_A, PROJECT_B = uuid.uuid4(), uuid.uuid4()
PLATFORM_LOGIN = "bam_platform_job_t"
NOW = datetime.now(UTC)


@dataclass
class World:
    dsn: str
    database: str
    sessions: RoutedSessions
    manager: PrincipalPoolManager
    platform: PlatformJobs

    def root(self) -> "psycopg.Connection[tuple[object, ...]]":
        url = make_url(self.dsn).set(database=self.database)
        return psycopg.connect(url.render_as_string(hide_password=False), autocommit=True)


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
    name = "plat_jobs_" + uuid.uuid4().hex[:10]
    with psycopg.connect(dsn, autocommit=True) as root:
        assert root.execute(
            "SELECT current_setting('bam.fixed_login_fixture',true)"
        ).fetchone() == ("owned-9adc59",)
        for role in ("bam_guard_owner", "bam_platform_owner", PLATFORM_LOGIN):
            assert (
                root.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone() is None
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
    platform: PlatformJobs | None = None
    try:
        with admin_engine.begin() as conn:
            install_registry(conn)
            conn.execute(
                text(
                    "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES "
                    "(:a,'Tenant A','ACTIVE',1),(:b,'Tenant B','ACTIVE',1)"
                ),
                {"a": A, "b": B},
            )
            for tenant, project in ((A, PROJECT_A), (B, PROJECT_B)):
                conn.execute(
                    text(
                        "INSERT INTO sbam.projects(id,tenant_id,name,state,status,row_version,"
                        "allow_restricted) VALUES(:p,:t,:n,'IDLE','ACTIVE',1,false)"
                    ),
                    {"p": project, "t": tenant, "n": str(project)},
                )
            install_barriers(conn)
            revoke_legacy_runtime(conn)
            for tenant in (A, B):
                for purpose in (PrincipalPurpose.JOB, PrincipalPurpose.PRIVATE):
                    binding, _ = provision_principal(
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
            install_platform_interface(conn, job_login=PLATFORM_LOGIN, password="plat-secret")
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
        sessions = RoutedSessions(manager, mode=RoutingMode.ON)
        tmp = tmp_path_factory.mktemp("platform")
        secret = Path(tmp) / "secret"
        secret.write_text("plat-secret")
        secret.chmod(0o600)
        cfg_file = Path(tmp) / "platform.json"
        import json

        cfg_file.write_text(
            json.dumps(
                {
                    "host": "unused",
                    "port": 5432,
                    "database": name,
                    "login": PLATFORM_LOGIN,
                    "secret_file": str(secret),
                    "sslmode": "disable",
                }
            )
        )
        cfg_file.chmod(0o600)
        platform = PlatformJobs.from_config(cfg_file)
        # The fixture reaches the owned socket instead of host/port: rebuild the engine only.
        platform._engine.dispose()
        platform._engine = make_engine(
            url.set(
                drivername="postgresql+psycopg", username=PLATFORM_LOGIN, password="plat-secret"
            ).render_as_string(hide_password=False),
            poolclass=NullPool,
        )
        yield World(maintenance, name, sessions, manager, platform)
    finally:
        if platform is not None:
            platform.close()
        if manager is not None:
            manager.close()
        admin_engine.dispose()
        with psycopg.connect(dsn, autocommit=True) as root:
            root.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
            for login in [*logins, PLATFORM_LOGIN]:
                root.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(login)))
                root.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(login)))
            root.execute("DROP OWNED BY bam_platform_owner")
            root.execute("DROP ROLE bam_platform_owner")
            root.execute("DROP ROLE bam_guard_owner")


def _audit(conn: Any, tenant: uuid.UUID | None, entity: str, entity_id: str) -> uuid.UUID:
    identity = uuid.uuid4()
    conn.execute(
        "INSERT INTO sbam.audit_log(id,tenant_id,actor_id,action,entity_type,entity_id,"
        "correlation_id,at) VALUES(%s,%s,'t','X',%s,%s,'c',now())",
        (identity, tenant, entity, entity_id),
    )
    return identity


# --- 1 outbox ---


def test_job01_outbox_dispatch_is_tenant_local_per_job_principal(world: World) -> None:
    from sbam_api.audit.outbox import OutboxItem, dispatch_pending

    with world.root() as root:
        for tenant in (A, B):
            audit = _audit(root, tenant, "route", f"outbox-{tenant}")
            root.execute(
                "INSERT INTO sbam.notification_outbox(id,tenant_id,audit_id,type,payload,attempts) "
                "VALUES(%s,%s,%s,'x.y','{}',0)",
                (uuid.uuid4(), tenant, audit),
            )

    class Sink:
        def __init__(self) -> None:
            self.seen: list[uuid.UUID] = []

        def send(self, item: OutboxItem) -> None:
            self.seen.append(item.tenant_id)

    sink = Sink()
    from sbam_api.analytics import Analytics

    class NoAnalytics(Analytics):
        def __init__(self) -> None: ...

        def send(self, session: Any, rows: Any) -> int:
            return 0

    sent = dispatch_pending(world.sessions, sink, 100, NoAnalytics())
    assert sent == 2 and sorted(sink.seen, key=str) == sorted([A, B], key=str)
    with world.root() as root:
        assert root.execute(
            "SELECT count(*) FROM sbam.notification_outbox WHERE dispatched_at IS NULL"
        ).fetchone() == (0,)


# --- 2 idp relay / converge / clear ---


def test_job02_idp_sync_relay_converges_every_tenant_without_a_cross_tenant_identity(
    world: World,
) -> None:
    from sbam_api.identity.idp_sync import converge_pending

    users = {A: uuid.uuid4(), B: uuid.uuid4()}
    with world.root() as root:
        for tenant, user in users.items():
            root.execute(
                "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version,"
                "idp_sync_pending_at,idp_synced_roles) VALUES(%s,%s,%s,'{sbam-fde}','ACTIVE',1,"
                "now()-interval '5 minutes','{}')",
                (user, tenant, str(user)),
            )

    class Admin:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def set_enabled(self, sub: str, enabled: bool) -> None:
            self.calls.append(f"enable:{sub}")

        def set_roles(self, sub: str, before: list[str], after: list[str]) -> None:
            self.calls.append(f"roles:{sub}")

        def logout(self, sub: str) -> None:
            self.calls.append(f"logout:{sub}")

    admin = Admin()
    done, failed = converge_pending(world.sessions, admin, datetime.now(UTC))  # type: ignore[arg-type]
    assert (done, failed) == (2, 0)
    assert {f"enable:{u}" for u in map(str, users.values())} <= set(admin.calls)
    with world.root() as root:
        assert root.execute(
            "SELECT count(*) FROM sbam.users WHERE idp_sync_pending_at IS NOT NULL"
        ).fetchone() == (0,)


# --- 3 llm derivative sweep ---


def test_job03_llm_derivative_sweep_deletes_only_each_tenants_expired_rows(world: World) -> None:
    from sbam_api.llm.derivative_sweep import SweepResult, sweep_llm_derivatives

    with world.root() as root:
        for tenant in (A, B):
            for n, age in enumerate((40, 1)):
                root.execute(
                    "INSERT INTO sbam.llm_derivatives(id,tenant_id,project_id,cache_key,alias,"
                    "prompt_id,prompt_version,output,tokens_in,tokens_out,cost_usd,hits,"
                    "row_version,created_at) VALUES(%s,%s,%s,%s,'a','p','1','{}',0,0,0,0,1,"
                    "now()-make_interval(days=>%s))",
                    (
                        uuid.uuid4(),
                        tenant,
                        PROJECT_A if tenant == A else PROJECT_B,
                        f"{tenant}-{n}",
                        age,
                    ),
                )
    as_of = datetime.now(UTC)
    total = run_per_tenant(
        world.sessions,
        "llm derivative sweep",
        lambda tenant, session: sweep_llm_derivatives(session, as_of, 30, "corr", tenant),
        lambda a, b: SweepResult(ttl_days=30, deleted=a.deleted + b.deleted),
        SweepResult(ttl_days=30),
    )
    assert total.deleted == 2
    with world.root() as root:
        assert root.execute("SELECT count(*) FROM sbam.llm_derivatives").fetchone() == (2,)
        assert root.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action='LLM_DERIVATIVES_SWEPT' "
            "AND tenant_id IS NOT NULL"
        ).fetchone() == (
            2,
        )  # one evidence row per tenant, never a NULL tenant


# --- 4 derived-file sweep ---


class FakeStorage:
    def __init__(self, files: dict[str, datetime]) -> None:
        self.files = dict(files)
        self.deleted: list[str] = []

    def list_keys(self, prefix: str) -> Iterator[Any]:
        from sbam_api.storage.base import ListedObject

        for key, modified in list(self.files.items()):
            if key.startswith(prefix):
                yield ListedObject(key, 1, modified)

    def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.files.pop(key, None)


def test_job04_derived_sweep_never_judges_another_tenants_files(world: World) -> None:
    from sbam_api.ingest.derived_sweep import SweepResult, sweep_derived_files

    old = NOW - timedelta(days=30)
    a_file = f"{A}/{PROJECT_A}/derived/{'a' * 64}"
    b_file = f"{B}/{PROJECT_B}/derived/{'b' * 64}"
    storage = FakeStorage({a_file: old, b_file: old})
    total = run_per_tenant(
        world.sessions,
        "derived file sweep",
        lambda tenant, session: sweep_derived_files(session, storage, NOW, "corr", tenant),  # type: ignore[arg-type]
        lambda a, b: SweepResult(
            scopes=a.scopes + b.scopes,
            listed=a.listed + b.listed,
            deleted=a.deleted + b.deleted,
            young=a.young + b.young,
            failed=a.failed + b.failed,
        ),
        SweepResult(),
    )
    assert set(storage.deleted) == {a_file, b_file}  # each tenant's own unreferenced file, once
    assert total.deleted == 2 and total.failed == 0
    with world.root() as root:
        assert root.execute(
            "SELECT count(*) FROM sbam.audit_log WHERE action='DERIVED_FILES_SWEPT' "
            "AND tenant_id IS NOT NULL"
        ).fetchone() == (2,)


# --- 5 upload cleanup: tenant reservations + global orphan discovery ---


def test_job05_upload_orphans_account_for_every_tenant_and_are_never_deleted(
    world: World, tmp_path: Path
) -> None:
    from sbam_api.ingest.cleanup import count_orphans

    owned_a, owned_b, stray = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with world.root() as root:
        for tenant, project, rid in ((A, PROJECT_A, owned_a), (B, PROJECT_B, owned_b)):
            owner = uuid.uuid4()
            root.execute(
                "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) "
                "VALUES(%s,%s,%s,'{sbam-fde}','ACTIVE',1)",
                (owner, tenant, str(owner)),
            )
            root.execute(
                "INSERT INTO sbam.upload_reservations(id,tenant_id,project_id,user_id,batch_id,"
                "name,size,mime,status,expires_at,row_version) "
                "VALUES(%s,%s,%s,%s,%s,'f',1,'text/plain','RESERVED',now(),1)",
                (rid, tenant, project, owner, uuid.uuid4()),
            )
    # Reservations of BOTH tenants are visible to the platform routine; a staged file of tenant B
    # must not be reported as an orphan just because the caller works for tenant A.
    staging = tmp_path
    for rid in (owned_a, owned_b, stray):
        (staging / str(rid)).write_text("x")
        os.utime(staging / str(rid), (NOW.timestamp() - 10**7, NOW.timestamp() - 10**7))
    found = world.platform.known_upload_ids([owned_a, owned_b, stray])
    assert found == {owned_a, owned_b}  # reservations of BOTH tenants, never the stray id
    assert count_orphans(world.platform.known_upload_ids, staging, NOW) == 1  # only the stray file
    assert all((staging / str(rid)).exists() for rid in (owned_a, owned_b, stray))  # no deletion


# --- 6 rekey (PRIVATE principal) ---


def test_job06_private_stores_are_reached_only_through_the_private_principal(world: World) -> None:
    for tenant in (A, B):
        session = world.sessions.for_tenant(tenant, PrincipalPurpose.PRIVATE)
        try:
            assert (
                session.execute(text("SELECT count(*) FROM sbam.project_connections")).scalar_one()
                == 0
            )
        finally:
            session.close()
        job = world.sessions.for_tenant(tenant, PrincipalPurpose.JOB)
        try:
            with pytest.raises(Exception, match="permission denied"):
                job.execute(text("SELECT count(*) FROM sbam.project_connections"))
        finally:
            job.rollback()
            job.close()


# --- 7 keycloak events import (platform routines) ---


def test_job07_keycloak_events_import_through_platform_routines_only(world: World) -> None:
    from sbam_api.identity.keycloak_events import (
        ADMIN_ENTITY,
        EVENT_ENTITY,
        import_keycloak_events_platform,
    )

    user = uuid.uuid4()
    with world.root() as root:
        root.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) "
            "VALUES(%s,%s,%s,'{sbam-fde}','ACTIVE',1)",
            (user, A, str(user)),
        )
    t = int(NOW.timestamp() * 1000)

    class Feed:
        def events(self, since_ms: int) -> list[dict[str, Any]]:
            return [
                {
                    "id": "ev-1",
                    "time": t,
                    "type": "LOGIN",
                    "userId": str(user),
                    "clientId": "c",
                    "ipAddress": "10.1.2.3",
                },
                {
                    "id": "ev-2",
                    "time": t,
                    "type": "LOGIN_ERROR",
                    "userId": "ghost",
                    "clientId": "c",
                    "ipAddress": "10.1.2.4",
                    "error": "bad",
                },
            ]

        def admin_events(self, since_ms: int) -> list[dict[str, Any]]:
            return []

    first = import_keycloak_events_platform(world.platform, Feed(), NOW, "corr-1")
    again = import_keycloak_events_platform(world.platform, Feed(), NOW, "corr-2")
    assert (first.read, first.written, first.already) == (2, 2, 0)
    assert (again.written, again.already) == (0, 2)  # replay: each event once
    with world.root() as root:
        rows: dict[object, object] = dict(
            root.execute(
                "SELECT entity_id, tenant_id::text FROM sbam.audit_log WHERE entity_type=%s",
                (EVENT_ENTITY,),
            ).fetchall()  # type: ignore[arg-type]
        )
        assert rows["ev-1"] == str(A)  # attributed to the user's tenant by the routine
        assert rows["ev-2"] is None  # unknown user: a platform (NULL tenant) row
    assert ADMIN_ENTITY == "keycloak_admin_event"


# --- the platform identity itself is minimal ---


def test_job08_platform_login_can_execute_only_the_three_routines_and_touch_no_table(
    world: World,
) -> None:
    with psycopg.connect(
        make_url(world.dsn)
        .set(username=PLATFORM_LOGIN, password="plat-secret")
        .render_as_string(hide_password=False)
    ) as conn:
        for table in ("audit_log", "users", "upload_reservations", "tenants", "projects"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(f"SELECT count(*) FROM sbam.{table}")  # noqa: S608
            conn.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("DELETE FROM sbam.audit_log")
        conn.rollback()
        # bounded and validated: an oversized or malformed call is refused, not truncated
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            conn.execute(
                "SELECT * FROM bam_platform.known_upload_ids_v1(%s)", ([uuid.uuid4()] * 501,)
            )
        conn.rollback()
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            conn.execute("SELECT bam_platform.last_audit_written_v1(%s)", ("Bad Entity; DROP",))
    for role in (A, B):  # tenant principals have no EXECUTE on the platform schema
        binding = world.manager.directory.resolve(role, PrincipalPurpose.JOB)
        with psycopg.connect(
            make_url(world.dsn).set(username=binding.login).render_as_string(hide_password=False)
        ) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("SELECT * FROM bam_platform.known_upload_ids_v1(%s)", ([],))


def test_job09_platform_interface_fails_closed_when_unavailable(world: World) -> None:
    broken = PlatformJobs(make_engine("postgresql+psycopg://nobody@/none?host=/nonexistent"))
    with pytest.raises(PlatformUnavailableError):
        broken.known_upload_ids([uuid.uuid4()])
    broken.close()
