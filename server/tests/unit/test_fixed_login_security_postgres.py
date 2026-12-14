"""Actual restricted-role tests, only against the owned Unix-socket qualification fixture.

No Compose/demo/live DSN is accepted. The outer bounded-container runner owns the socket,
server marker and cleanup; without its explicit synthetic DSN these cases are skipped.
"""

import os
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from psycopg import sql
from sbam_api.db.session import make_engine
from sbam_api.tenancy.principal_registry import register_principal, retire_principal
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.principal_sessions import (
    PrincipalBinding,
    PrincipalCapability,
    PrincipalPurpose,
    PrincipalSessions,
    PrincipalUnavailableError,
    verify_principal,
)
from sqlalchemy import URL, Engine
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

A, B = uuid.UUID(int=1), uuid.UUID(int=2)


@dataclass
class World:
    url: str
    engine: Engine
    a: PrincipalBinding
    b: PrincipalBinding
    command: PrincipalBinding
    retire: PrincipalBinding
    until: datetime
    operations: dict[str, uuid.UUID]
    oids: dict[str, int]

    def connect(self, binding: PrincipalBinding) -> psycopg.Connection[tuple[object, ...]]:
        return psycopg.connect(
            make_url(self.url).set(username=binding.login).render_as_string(hide_password=False)
        )


@pytest.fixture(scope="module")
def world() -> Iterator[World]:
    dsn = os.environ.get("BAM_FIXED_LOGIN_TEST_DSN")
    if dsn is None:
        pytest.skip("no owned fixed-login qualification DSN")
    base = make_url(dsn)
    if (
        base.host is not None
        or base.username != "harness_owner"
        or base.database != "labcontrol"
        or base.query
        != {"host": "/tmp/bam-q-9adc59-socket"}  # noqa: S108 - exact owned fixture socket
    ):
        pytest.fail("only the explicit owned qualification Unix socket is accepted")
    name = "fixed_login_" + uuid.uuid4().hex[:12]
    prefix = "fixed_" + uuid.uuid4().hex[:8]
    roles = [prefix + suffix for suffix in ("_read_a", "_read_b", "_command", "_retire", "_unsafe")]
    with psycopg.connect(dsn, autocommit=True) as root:
        assert root.execute(
            "SELECT current_setting('bam.fixed_login_fixture',true)"
        ).fetchone() == ("owned-9adc59",)
        # Never adopt/drop an existing owner or role. Every object removed below was created here.
        assert (
            root.execute("SELECT 1 FROM pg_roles WHERE rolname='bam_guard_owner'").fetchone()
            is None
        )
        root.execute("CREATE ROLE bam_guard_owner NOLOGIN NOSUPERUSER NOBYPASSRLS")
        root.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        for role in roles:
            root.execute(
                sql.SQL("CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS").format(
                    sql.Identifier(role)
                )
            )
    url = base.set(database=name).render_as_string(hide_password=False)
    engine = make_engine(url, poolclass=NullPool)
    bindings = [
        PrincipalBinding(t, role, name, 1, purpose)
        for t, role, purpose in zip(
            (A, B, A, A),
            roles,
            (
                PrincipalPurpose.READ,
                PrincipalPurpose.READ,
                PrincipalPurpose.COMMAND,
                PrincipalPurpose.JOB,
            ),
            strict=False,
        )
    ]
    until = datetime.now(UTC) + timedelta(hours=1)
    oids: dict[str, int] = {}
    operations = {role: uuid.uuid4() for role in roles}
    try:
        with engine.begin() as conn:
            install_registry(conn)
            for binding in bindings:
                oid = conn.exec_driver_sql(
                    "SELECT oid FROM pg_roles WHERE rolname=%s", (binding.login,)
                ).scalar_one()
                oids[binding.login] = oid
                register_principal(
                    conn,
                    binding,
                    role_oid=oid,
                    valid_until=until,
                    operation_id=operations[binding.login],
                )
            conn.exec_driver_sql("""
                REVOKE CREATE ON SCHEMA public FROM PUBLIC;
                CREATE TABLE public.fixed_rows(tenant_id uuid NOT NULL,payload text NOT NULL);
                INSERT INTO public.fixed_rows VALUES
                  ('00000000-0000-0000-0000-000000000001','A'),
                  ('00000000-0000-0000-0000-000000000002','B');
                ALTER TABLE public.fixed_rows OWNER TO bam_guard_owner;
                ALTER TABLE public.fixed_rows ENABLE ROW LEVEL SECURITY;
                ALTER TABLE public.fixed_rows FORCE ROW LEVEL SECURITY;
                CREATE POLICY fixed_tenant ON public.fixed_rows
                 USING(tenant_id=(SELECT tenant_id FROM bam_guard.tenant_binding()));
                CREATE FUNCTION bam_guard.human_command(actor uuid) RETURNS text
                 LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
                  SELECT 'synthetic-only'::text $$;
                ALTER FUNCTION bam_guard.human_command(uuid) OWNER TO bam_guard_owner;
                REVOKE ALL ON FUNCTION bam_guard.human_command(uuid) FROM PUBLIC;
            """)
            for binding in bindings:
                conn.exec_driver_sql(
                    sql.SQL("GRANT SELECT ON public.fixed_rows TO {}")
                    .format(sql.Identifier(binding.login))
                    .as_string()
                )
            conn.exec_driver_sql(
                sql.SQL("GRANT EXECUTE ON FUNCTION bam_guard.human_command(uuid) TO {}")
                .format(sql.Identifier(bindings[2].login))
                .as_string()
            )
        yield World(
            url, engine, bindings[0], bindings[1], bindings[2], bindings[3], until, operations, oids
        )
    finally:
        engine.dispose()
        with psycopg.connect(dsn, autocommit=True) as root:
            root.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
            for role in roles:
                root.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
            root.execute("DROP ROLE bam_guard_owner")


def test_fixed_pg01_actual_role_row_filter_and_guc_spoof(world: World) -> None:
    for binding, expected in ((world.a, "A"), (world.b, "B")):
        with world.connect(binding) as conn:
            conn.execute("SET app.tenant_id='forged'; SET app.rls_bypass='on'")
            assert conn.execute("SELECT payload FROM public.fixed_rows").fetchall() == [(expected,)]
            assert conn.execute("SELECT purpose FROM bam_guard.tenant_binding()").fetchone() == (
                binding.purpose.value,
            )


def test_fixed_pg02_actual_role_no_mapping_mutation_or_actor_entry(world: World) -> None:
    attacks = [
        "SELECT * FROM bam_guard.principal_bindings",
        "UPDATE bam_guard.principal_bindings SET purpose='command'",
        "SELECT bam_guard.human_command('00000000-0000-0000-0000-000000000001')",
        "CREATE FUNCTION bam_guard.bad() RETURNS int LANGUAGE sql AS 'SELECT 1'",
        "TRUNCATE public.fixed_rows",
        "INSERT INTO public.fixed_rows VALUES('00000000-0000-0000-0000-000000000001','bad')",
        sql.SQL("SET ROLE {}").format(sql.Identifier(world.b.login)).as_string(),
        sql.SQL("SET SESSION AUTHORIZATION {}").format(sql.Identifier(world.b.login)).as_string(),
    ]
    for statement in attacks:
        with world.connect(world.a) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)
    with world.connect(world.command) as conn:
        assert conn.execute(
            "SELECT bam_guard.human_command('00000000-0000-0000-0000-000000000001')"
        ).fetchone() == ("synthetic-only",)


def test_fixed_pg03_exact_registration_replay_and_attribution_conflict(world: World) -> None:
    with world.engine.begin() as conn:
        register_principal(
            conn,
            world.a,
            role_oid=world.oids[world.a.login],
            valid_until=world.until,
            operation_id=world.operations[world.a.login],
        )
        assert (
            conn.exec_driver_sql(
                "SELECT count(*) FROM bam_guard.principal_events WHERE role_name=%s",
                (world.a.login,),
            ).scalar_one()
            == 1
        )
    with pytest.raises(Exception, match="already reserved"):
        with world.engine.begin() as conn:
            register_principal(
                conn,
                replace(world.a, tenant_id=B),
                role_oid=world.oids[world.a.login],
                valid_until=world.until,
                operation_id=world.operations[world.a.login],
            )


def test_fixed_pg04_mapping_and_receipt_immutable_even_owner_dml(world: World) -> None:
    for statement in [
        "UPDATE bam_guard.principal_bindings SET tenant_id=gen_random_uuid()",
        "DELETE FROM bam_guard.principal_bindings",
        "TRUNCATE bam_guard.principal_bindings CASCADE",
        "DELETE FROM bam_guard.principal_events",
        "UPDATE bam_guard.principal_events SET purpose='command'",
        "TRUNCATE bam_guard.principal_events",
    ]:
        with pytest.raises(Exception, match=r"immutable|transition refused"):
            with world.engine.begin() as conn:
                conn.exec_driver_sql(statement)


def test_fixed_pg05_role_privilege_drift_and_purpose_rejected(world: World) -> None:
    own = make_url(world.url).set(username=world.a.login)
    runtime = make_engine(own.render_as_string(hide_password=False), poolclass=NullPool)
    try:
        with runtime.connect() as conn:
            verify_principal(conn, world.a)
            with pytest.raises(PrincipalUnavailableError):
                verify_principal(conn, replace(world.a, purpose=PrincipalPurpose.COMMAND))
        with world.engine.begin() as conn:
            conn.exec_driver_sql(
                sql.SQL("ALTER ROLE {} BYPASSRLS").format(sql.Identifier(world.a.login)).as_string()
            )
        with runtime.connect() as conn:
            with pytest.raises(PrincipalUnavailableError):
                verify_principal(conn, world.a)
    finally:
        with world.engine.begin() as conn:
            conn.exec_driver_sql(
                sql.SQL("ALTER ROLE {} NOBYPASSRLS")
                .format(sql.Identifier(world.a.login))
                .as_string()
            )
        runtime.dispose()


def test_fixed_pg06_default_acl_future_function_and_existing_schema_refusal(world: World) -> None:
    with world.engine.begin() as conn:
        with pytest.raises(ValueError, match="existing"):
            install_registry(conn)
        conn.exec_driver_sql("SET LOCAL ROLE bam_guard_owner")
        conn.exec_driver_sql(
            "CREATE FUNCTION bam_guard.future_function() RETURNS int LANGUAGE sql AS 'SELECT 1'"
        )
        conn.exec_driver_sql("RESET ROLE")
        assert not conn.exec_driver_sql(
            "SELECT has_function_privilege(%s,'bam_guard.future_function()','EXECUTE')",
            (world.a.login,),
        ).scalar_one()


def test_fixed_pg07_retirement_waits_for_held_credential_guard(world: World) -> None:
    binding = world.retire
    op = uuid.uuid4()
    with world.connect(binding) as old, ThreadPoolExecutor(max_workers=1) as pool:
        assert old.execute("SELECT tenant_id FROM bam_guard.tenant_binding()").fetchone() == (A,)
        with psycopg.connect(world.url) as observer:
            observed = old.execute("SELECT pg_backend_pid()").fetchone()
            assert observed is not None
            before = observer.execute(
                "SELECT count(*) FROM bam_guard.principal_events WHERE role_name=%s",
                (binding.login,),
            ).fetchone()

        def retire() -> None:
            with world.engine.begin() as conn:
                conn.exec_driver_sql("SET LOCAL lock_timeout='4s'")
                retire_principal(conn, role_oid=world.oids[binding.login], operation_id=op)

        future = pool.submit(retire)
        try:
            deadline = time.monotonic() + 3
            blocked = False
            while time.monotonic() < deadline:
                with psycopg.connect(world.url) as observer:
                    probe = observer.execute(
                        "SELECT EXISTS(SELECT 1 FROM pg_stat_activity a "
                        "WHERE %s=ANY(pg_blocking_pids(a.pid)))",
                        (observed[0],),
                    ).fetchone()
                    assert probe is not None
                    blocked = bool(probe[0])
                if blocked:
                    break
                time.sleep(0.02)
            assert blocked and not future.done()
        finally:
            old.commit()
        future.result(timeout=5)
        assert old.execute("SELECT * FROM bam_guard.tenant_binding()").fetchall() == []
    with world.engine.begin() as conn:
        retire_principal(conn, role_oid=world.oids[binding.login], operation_id=op)
        after = conn.exec_driver_sql(
            "SELECT count(*) FROM bam_guard.principal_events WHERE role_name=%s", (binding.login,)
        ).scalar_one()
        assert before is not None and after == before[0] + 1
    with pytest.raises(Exception, match="identity already reserved"):
        with world.engine.begin() as conn:
            register_principal(
                conn,
                binding,
                role_oid=world.oids[binding.login],
                valid_until=world.until,
                operation_id=uuid.uuid4(),
            )


def test_fixed_pg08_caller_session_terminal_and_same_principal_after_commit(world: World) -> None:
    now = datetime.now(UTC)
    credential = URL.create(
        "postgresql+psycopg",
        username=world.a.login,
        password="synthetic",  # noqa: S106 - no real password or TLS endpoint
        host="fixture.invalid",
        database=world.a.database,
        query={"sslmode": "verify-full"},
    )
    cap = PrincipalCapability(world.a, credential, now, now + timedelta(seconds=60))

    def factory(_: URL) -> Engine:
        # Only the fixture transports SQL over its owned Unix socket; this does NOT prove TLS.
        url = make_url(world.url).set(username=world.a.login)
        return make_engine(url.render_as_string(hide_password=False), poolclass=NullPool)

    sessions = PrincipalSessions(issue=lambda _: cap, max_connections=1, factory=factory)
    with sessions.open(world.a) as session:
        assert (
            session.connection()
            .exec_driver_sql("SELECT payload FROM public.fixed_rows")
            .scalar_one()
            == "A"
        )
        session.commit()
        assert (
            session.connection()
            .exec_driver_sql("SELECT purpose FROM bam_guard.tenant_binding()")
            .scalar_one()
            == "read"
        )
        with pytest.raises(PrincipalUnavailableError, match="budget"):
            with sessions.open(world.a):
                pytest.fail("must not obtain excess connection")
    with pytest.raises(Exception, match="permanently closed"):
        session.connection()


def test_fixed_pg09_preexisting_owner_default_grants_cannot_leak_future_helpers(
    world: World,
) -> None:
    name = "default_acl_" + uuid.uuid4().hex[:12]
    with psycopg.connect(world.url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = make_url(world.url).set(database=name).render_as_string(hide_password=False)
    engine = make_engine(url, poolclass=NullPool)
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql(
                sql.SQL(
                    "ALTER DEFAULT PRIVILEGES FOR ROLE bam_guard_owner "
                    "GRANT EXECUTE ON FUNCTIONS TO {}"
                )
                .format(sql.Identifier(world.a.login))
                .as_string()
            )
        with engine.begin() as conn:
            with pytest.raises(ValueError, match="pre-existing default ACLs"):
                install_registry(conn)
            assert conn.exec_driver_sql("SELECT to_regnamespace('bam_guard')").scalar_one() is None
    finally:
        engine.dispose()
        with psycopg.connect(world.url, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def test_fixed_pg10_expiry_is_checked_after_retirement_wait_rollback(world: World) -> None:
    from queue import Queue

    role = next(role for role in world.operations if role.endswith("_unsafe"))
    binding = replace(world.a, login=role, credential_generation=2)
    with world.engine.begin() as conn:
        oid = conn.exec_driver_sql(
            "SELECT oid FROM pg_roles WHERE rolname=%s", (role,)
        ).scalar_one()
        now = conn.exec_driver_sql("SELECT clock_timestamp()").scalar_one()
        expires = now + timedelta(seconds=2)
        register_principal(
            conn, binding, role_oid=oid, valid_until=expires, operation_id=uuid.uuid4()
        )
    ready: Queue[int] = Queue()

    def lookup() -> list[tuple[object, ...]]:
        with world.connect(binding) as conn:
            ready.put(conn.info.backend_pid)
            return conn.execute("SELECT * FROM bam_guard.tenant_binding()").fetchall()

    with (
        psycopg.connect(world.url) as retiring,
        psycopg.connect(world.url, autocommit=True) as observer,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        retiring.execute("SELECT bam_guard.retire_principal(%s::oid,%s)", (oid, uuid.uuid4()))
        future = pool.submit(lookup)
        try:
            pid = ready.get(timeout=2)
            deadline = time.monotonic() + 3
            blocked = False
            while time.monotonic() < deadline:
                row = observer.execute(
                    "SELECT cardinality(pg_blocking_pids(%s))>0", (pid,)
                ).fetchone()
                assert row is not None
                blocked = bool(row[0])
                if blocked:
                    break
                time.sleep(0.01)
            assert blocked and not future.done()
            while time.monotonic() < deadline:
                row = observer.execute("SELECT clock_timestamp()>=%s", (expires,)).fetchone()
                assert row is not None
                if row[0]:
                    break
                time.sleep(0.02)
            else:
                pytest.fail("server expiry deadline not reached within bounded test")
        finally:
            retiring.rollback()
        assert future.result(timeout=4) == []


def test_fixed_pg11_role_flags_are_refreshed_after_credential_wait(world: World) -> None:
    from queue import Queue

    ready: Queue[int] = Queue()

    def lookup() -> list[tuple[object, ...]]:
        with world.connect(world.command) as conn:
            ready.put(conn.info.backend_pid)
            return conn.execute("SELECT * FROM bam_guard.tenant_binding()").fetchall()

    with psycopg.connect(world.url) as retiring, ThreadPoolExecutor(max_workers=1) as pool:
        retiring.execute(
            "SELECT bam_guard.retire_principal(%s::oid,%s)",
            (world.oids[world.command.login], uuid.uuid4()),
        )
        future = pool.submit(lookup)
        try:
            pid = ready.get(timeout=2)
            deadline = time.monotonic() + 3
            blocked = False
            while time.monotonic() < deadline:
                with psycopg.connect(world.url, autocommit=True) as observer:
                    row = observer.execute(
                        "SELECT cardinality(pg_blocking_pids(%s))>0", (pid,)
                    ).fetchone()
                    assert row is not None
                    blocked = bool(row[0])
                if blocked:
                    break
                time.sleep(0.01)
            assert blocked and not future.done()
            with world.engine.begin() as conn:
                conn.exec_driver_sql(
                    sql.SQL("ALTER ROLE {} BYPASSRLS")
                    .format(sql.Identifier(world.command.login))
                    .as_string()
                )
        finally:
            retiring.rollback()
        try:
            assert future.result(timeout=4) == []
        finally:
            with world.engine.begin() as conn:
                conn.exec_driver_sql(
                    sql.SQL("ALTER ROLE {} NOBYPASSRLS")
                    .format(sql.Identifier(world.command.login))
                    .as_string()
                )


def test_fixed_pg12_definer_temp_path_and_temp_relation_shadow_fail_closed(world: World) -> None:
    with world.engine.connect() as conn:
        configs = conn.exec_driver_sql(
            "SELECT p.proname,p.proconfig FROM pg_proc p JOIN pg_namespace n "
            "ON n.oid=p.pronamespace WHERE n.nspname='bam_guard' "
            "AND p.proname IN ('tenant_binding','register_principal','retire_principal',"
            "'binding_transition','reject_evidence_change')"
        ).all()
        assert len(configs) == 5
        assert all(
            row[1][0].replace(" ", "") == "search_path=pg_catalog,pg_temp" for row in configs
        )
    with world.connect(world.a) as conn:
        conn.execute("CREATE TEMP TABLE principal_bindings(tenant_id uuid)")
        conn.execute("INSERT INTO principal_bindings VALUES(%s)", (B,))
        conn.execute("SET search_path=pg_temp,public,pg_catalog")
        # The helper uses its protected mapping, then denies a runtime relation owner;
        # it cannot read the forged temp mapping or adopt caller search_path.
        assert conn.execute("SELECT * FROM bam_guard.tenant_binding()").fetchall() == []


def test_fixed_pg13_failed_session_cleanup_closes_real_driver_and_transaction(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sbam_api.tenancy.connection_budget import PrincipalConnectionBudget
    from sbam_api.tenancy.principal_sessions import PrincipalCleanupError

    now = datetime.now(UTC)
    capability = PrincipalCapability(
        world.a,
        URL.create(
            "postgresql+psycopg",
            username=world.a.login,
            password="synthetic",  # noqa: S106
            host="fixture.invalid",
            database=world.a.database,
            query={"sslmode": "verify-full"},
        ),
        now,
        now + timedelta(seconds=60),
    )
    process = PrincipalConnectionBudget(limit=1, per_tenant_limit=1)
    shared = PrincipalConnectionBudget(limit=1, per_tenant_limit=1)
    monkeypatch.setattr("sbam_api.tenancy.principal_sessions.PROCESS_CONNECTION_CEILING", process)

    def factory(_: URL) -> Engine:
        url = make_url(world.url).set(username=world.a.login)
        return make_engine(url.render_as_string(hide_password=False), poolclass=NullPool)

    provider = PrincipalSessions(
        issue=lambda _: capability, max_connections=1, shared_budget=shared, factory=factory
    )

    def fail() -> None:
        raise RuntimeError("private-cleanup-details")

    with pytest.raises(PrincipalCleanupError) as caught:
        with provider.open(world.a) as session:
            connection = session.connection()
            physical = connection.connection.driver_connection
            assert isinstance(physical, psycopg.Connection)
            assert connection.exec_driver_sql("SELECT current_user").scalar_one() == world.a.login
            monkeypatch.setattr(session, "rollback", fail)
            monkeypatch.setattr(session, "close", fail)
    assert isinstance(physical, psycopg.Connection)
    assert connection.closed and not connection.in_transaction() and physical.closed
    assert caught.value.connection_closed and not caught.value.capacity_retained
    assert process.snapshot().active == shared.snapshot().active == 0
    with provider.open(world.a) as session:
        assert session.connection().exec_driver_sql("SELECT 1").scalar_one() == 1
