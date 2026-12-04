# ruff: noqa: S608
"""Actual restricted-LOGIN privilege-plan tests in the owned synthetic fixture only.

Reuses the fixed-login qualification world (skipped without its explicit owned Unix-socket
DSN). Every object is synthetic and created/dropped here under a per-test `sbam` schema; no
live catalog, credential or table is touched.
"""

import inspect
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import psycopg
import pytest
from psycopg import sql
from sbam_api.tenancy.policy_catalog import SCHEMA
from sbam_api.tenancy.privilege_repository import (
    PrivilegePlan,
    PrivilegePlanError,
    RoutineAccess,
    RoutineGrant,
    ViewGrant,
    apply_privilege_plan,
    audit_privileges,
    routine_receipt,
    view_receipt,
)
from sbam_api.tenancy.tenant_policy_repository import (
    TenantPolicyTarget,
    install_fixed_tenant_policy,
)
from sqlalchemy import Connection
from test_fixed_login_security_postgres import A, B, World

pytest_plugins = ("test_fixed_login_security_postgres",)

P1, P2, P3 = (uuid.UUID(int=i) for i in (101, 102, 103))


@dataclass
class Fx:
    world: World
    owner: str
    roles: tuple[str, ...]

    @property
    def a(self) -> str:
        return self.world.a.login

    @property
    def b(self) -> str:
        return self.world.b.login

    @property
    def cmd(self) -> str:
        return self.world.command.login

    @property
    def job(self) -> str:
        return self.world.retire.login

    def run(self, *statements: str) -> None:
        with self.world.engine.begin() as conn:
            for statement in statements:
                conn.exec_driver_sql(statement, execution_options={"no_parameters": True})

    def ensure_view(self) -> None:
        with self.world.engine.begin() as conn:
            if conn.exec_driver_sql("SELECT to_regclass('sbam.projects_v')").scalar_one():
                return
        self.run(
            "CREATE VIEW sbam.projects_v WITH (security_barrier=true) AS "
            "SELECT id,name FROM sbam.projects",
            f"ALTER VIEW sbam.projects_v OWNER TO {q(self.owner)}",
        )

    def plan(self, **kw: object) -> PrivilegePlan:
        base: dict[str, object] = dict(
            owners=(self.owner,),
            revoke_roles=self.roles,
            relations=("projects", "assistant_threads"),
            revoke_public=True,
            default_acl_owners=(self.owner,),
            writers_drained=True,
        )
        return PrivilegePlan(**{**base, **kw})  # type: ignore[arg-type]

    def apply(self, plan: PrivilegePlan) -> None:
        with self.world.engine.begin() as conn:
            apply_privilege_plan(conn, plan)

    def audit(self, plan: PrivilegePlan) -> list[str]:
        with self.world.engine.begin() as conn:
            return audit_privileges(conn, plan)

    def has(self, role: str, relation: str, priv: str) -> bool:
        with self.world.engine.begin() as conn:
            return bool(
                conn.exec_driver_sql(
                    "SELECT has_table_privilege(%s,%s::regclass,%s)",
                    (role, f"{SCHEMA}.{relation}", priv),
                ).scalar_one()
            )


def install_barrier(conn: Connection, table: str) -> None:
    """Fresh synthetic table: restrictive barrier plus the explicit positive entry if offered."""
    target = TenantPolicyTarget(SCHEMA, table)
    if "positive_entry" in inspect.signature(install_fixed_tenant_policy).parameters:
        install_fixed_tenant_policy(conn, target, positive_entry=True)  # type: ignore[call-arg]
    else:  # legacy installer always added the positive entry
        install_fixed_tenant_policy(conn, target)


def q(role: str) -> str:
    return sql.Identifier(role).as_string()


@pytest.fixture
def fx(world: World) -> Iterator[Fx]:
    owner = "dom_" + uuid.uuid4().hex[:10]
    logins = (world.a.login, world.b.login, world.command.login, world.retire.login)
    fixture = Fx(world, owner, logins)
    with world.engine.begin() as conn:
        conn.exec_driver_sql(f"CREATE ROLE {q(owner)} NOLOGIN NOSUPERUSER NOBYPASSRLS")
        conn.exec_driver_sql(f"GRANT USAGE ON SCHEMA bam_guard TO {q(owner)}")
        conn.exec_driver_sql(f"GRANT EXECUTE ON FUNCTION bam_guard.tenant_binding() TO {q(owner)}")
        conn.exec_driver_sql(f"CREATE SCHEMA {SCHEMA} AUTHORIZATION {q(owner)}")
        conn.exec_driver_sql(
            f"CREATE TABLE {SCHEMA}.projects(id uuid PRIMARY KEY,tenant_id uuid,name text)"
        )
        conn.exec_driver_sql(
            f"CREATE TABLE {SCHEMA}.assistant_threads(id uuid PRIMARY KEY,tenant_id uuid,"
            "project_id uuid,user_id uuid,body text)"
        )
        conn.exec_driver_sql(
            f"INSERT INTO {SCHEMA}.projects VALUES(%s,%s,'pa'),(%s,%s,'pb'),(%s,NULL,'plat')",
            (P1, A, P2, B, P3),
        )
        conn.exec_driver_sql(
            f"INSERT INTO {SCHEMA}.assistant_threads VALUES(%s,%s,%s,%s,'secret-a'),"
            "(%s,%s,%s,%s,'secret-b')",
            (P1, A, P1, A, P2, B, P2, B),
        )
        for table in ("projects", "assistant_threads"):
            conn.exec_driver_sql(f"ALTER TABLE {SCHEMA}.{table} OWNER TO {q(owner)}")
        # Negative controls: legacy broad grants, PUBLIC, column grants and default ACLs.
        for role in logins:
            conn.exec_driver_sql(
                f"GRANT SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER ON "
                f"{SCHEMA}.projects,{SCHEMA}.assistant_threads TO {q(role)}"
            )
        conn.exec_driver_sql(f"GRANT USAGE ON SCHEMA {SCHEMA} TO PUBLIC")
        conn.exec_driver_sql(f"GRANT SELECT ON {SCHEMA}.projects TO PUBLIC")
        # The shared world deliberately grants this synthetic routine to the command login; this
        # module owns its own world instance, so remove it to test only the plan's own grants.
        conn.exec_driver_sql(
            "REVOKE EXECUTE ON FUNCTION bam_guard.human_command(uuid) "
            f"FROM {q(world.command.login)}"
        )
        conn.exec_driver_sql(f"GRANT CREATE ON SCHEMA {SCHEMA} TO PUBLIC")
        conn.exec_driver_sql(
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {q(owner)} IN SCHEMA {SCHEMA} "
            f"GRANT SELECT ON TABLES TO {q(world.a.login)},PUBLIC"
        )
        for table in ("projects", "assistant_threads"):
            install_barrier(conn, table)
        conn.exec_driver_sql(
            f"CREATE FUNCTION {SCHEMA}.project_count() RETURNS bigint LANGUAGE sql "
            "SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS "
            f"$$ SELECT count(*) FROM {SCHEMA}.projects $$"
        )
        conn.exec_driver_sql(f"ALTER FUNCTION {SCHEMA}.project_count() OWNER TO {q(owner)}")
    try:
        yield fixture
    finally:
        with world.engine.begin() as conn:
            conn.exec_driver_sql(f"DROP SCHEMA {SCHEMA} CASCADE")
            conn.exec_driver_sql(f"DROP OWNED BY {q(owner)}")
            conn.exec_driver_sql(f"DROP ROLE {q(owner)}")


def receipt(fx: Fx, kind: str, name: str) -> str:
    with fx.world.engine.begin() as conn:
        return (view_receipt if kind == "view" else routine_receipt)(conn, name)


def reader_view(fx: Fx, *roles: str) -> ViewGrant:
    fx.ensure_view()
    return ViewGrant(
        "projects_v",
        ("id", "name"),
        ("projects",),
        roles or (fx.a, fx.b),
        receipt_sha256=receipt(fx, "view", "sbam.projects_v"),
        aggregate_contract="tenant.project_names_aggregate",
    )


def command_routine(fx: Fx) -> RoutineGrant:
    signature = f"{SCHEMA}.project_count()"
    return RoutineGrant(
        signature,
        ("projects",),
        (fx.cmd,),
        RoutineAccess.TENANT_COMMAND,
        "joined.project_command",
        receipt_sha256=receipt(fx, "routine", signature),
    )


def connect_raises(world: World, binding: object, statement: str) -> None:
    with world.connect(binding) as conn:  # type: ignore[arg-type]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(statement)


def test_priv01_negative_control_then_plan_removes_raw_paths(fx: Fx) -> None:
    w = fx.world
    # Control: before the plan the generic login really has raw rights and sees RLS-visible rows.
    with w.connect(w.a) as conn:
        assert conn.execute("SELECT body FROM sbam.assistant_threads").fetchall() == [("secret-a",)]
    assert fx.has(fx.a, "assistant_threads", "TRUNCATE")
    plan = fx.plan(views=(reader_view(fx),), routines=(command_routine(fx),))
    assert fx.audit(plan)  # violations are detected before enforcement
    fx.apply(plan)
    assert fx.audit(plan) == []
    for binding in (w.a, w.b, w.command, w.retire):
        for statement in (
            "SELECT * FROM sbam.assistant_threads",
            "SELECT * FROM sbam.projects",
            "SELECT body FROM sbam.assistant_threads",
            "INSERT INTO sbam.projects VALUES (gen_random_uuid(),NULL,'x')",
            "UPDATE sbam.projects SET name='x'",
            "DELETE FROM sbam.projects",
            "TRUNCATE sbam.projects",
            "CREATE TABLE sbam.escape(i int)",
        ):
            connect_raises(w, binding, statement)


def test_priv02_positive_scoped_view_and_wrong_tenant_and_null_scope(fx: Fx) -> None:
    w = fx.world
    fx.apply(fx.plan(views=(reader_view(fx),)))
    with w.connect(w.a) as conn:
        assert conn.execute("SELECT name FROM sbam.projects_v").fetchall() == [("pa",)]
        conn.execute("SET app.tenant_id='forged'; SET app.rls_bypass='on'")
        assert conn.execute("SELECT name FROM sbam.projects_v").fetchall() == [("pa",)]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT tenant_id FROM sbam.projects")
    with w.connect(w.b) as conn:
        assert conn.execute("SELECT name FROM sbam.projects_v").fetchall() == [("pb",)]
    # The NULL-scope platform row is never a wildcard through the tenant exposure.
    with w.connect(w.a) as conn:
        assert ("plat",) not in conn.execute("SELECT name FROM sbam.projects_v").fetchall()


def test_priv03_command_routine_exact_signature_and_purpose_split(fx: Fx) -> None:
    w = fx.world
    fx.apply(fx.plan(routines=(command_routine(fx),)))
    with w.connect(w.command) as conn:
        assert conn.execute("SELECT sbam.project_count()").fetchone() == (1,)
    for binding in (w.a, w.b, w.retire):  # read/job principals never receive it
        connect_raises(w, binding, "SELECT sbam.project_count()")
    # PUBLIC EXECUTE was revoked in the same plan: no hidden path remains.
    assert fx.audit(fx.plan(routines=(command_routine(fx),))) == []


def test_priv04_default_acl_and_public_paths_closed_for_new_objects(fx: Fx) -> None:
    w = fx.world
    fx.apply(fx.plan(views=(reader_view(fx),)))
    fx.run(
        f"SET ROLE {q(fx.owner)}; CREATE TABLE sbam.later(i int); RESET ROLE",
    )
    assert not fx.has(fx.a, "later", "SELECT")
    connect_raises(w, w.a, "SELECT * FROM sbam.later")
    assert not fx.has(fx.b, "projects", "SELECT")  # PUBLIC SELECT was removed


def test_priv05_refusals_roll_back_everything(fx: Fx) -> None:
    fx.run(
        "ALTER FUNCTION sbam.project_count() RESET search_path",
    )
    bad_routine = command_routine(fx)
    with pytest.raises(PrivilegePlanError):
        fx.apply(fx.plan(views=(reader_view(fx),), routines=(bad_routine,)))
    assert fx.has(fx.a, "assistant_threads", "TRUNCATE")  # no partial revoke survived
    assert fx.has(fx.b, "projects", "SELECT")


@pytest.mark.parametrize(
    "mutation",
    [
        "ALTER FUNCTION sbam.project_count() SECURITY INVOKER",
        "CREATE FUNCTION sbam.project_count(a int) RETURNS bigint LANGUAGE sql "
        "SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$ SELECT 1::bigint $$",
        "CREATE OR REPLACE FUNCTION sbam.project_count() RETURNS bigint LANGUAGE sql "
        "SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS "
        "$$ SELECT current_setting('app.tenant_id')::bigint $$",
        "ALTER FUNCTION sbam.project_count() OWNER TO CURRENT_USER",
    ],
)
def test_priv06_function_escape_cases_refused(fx: Fx, mutation: str) -> None:
    fx.run(mutation)
    with pytest.raises(PrivilegePlanError):
        fx.apply(fx.plan(routines=(command_routine(fx),)))
    assert fx.has(fx.a, "projects", "TRUNCATE")


@pytest.mark.parametrize(
    "mutation",
    [
        "ALTER VIEW sbam.projects_v SET (security_barrier=false)",
        "ALTER VIEW sbam.projects_v SET (security_invoker=true)",
        "CREATE OR REPLACE VIEW sbam.projects_v WITH (security_barrier=true) AS SELECT "
        "p.id,p.name FROM sbam.projects p JOIN sbam.assistant_threads t ON t.id=p.id",
    ],
)
def test_priv07_unsafe_view_cases_refused(fx: Fx, mutation: str) -> None:
    fx.ensure_view()
    fx.run(mutation)
    with pytest.raises(PrivilegePlanError):
        fx.apply(fx.plan(views=(reader_view(fx),)))


def test_priv08_wrong_purpose_unbound_role_and_missing_contract_refused(fx: Fx) -> None:
    fx.run(
        "CREATE VIEW sbam.threads_v WITH (security_barrier=true) AS "
        "SELECT id FROM sbam.assistant_threads",
        f"ALTER VIEW sbam.threads_v OWNER TO {q(fx.owner)}",
    )
    rec = receipt(fx, "view", "sbam.threads_v")

    def threads(contract: str | None) -> ViewGrant:
        return ViewGrant(
            "threads_v", ("id",), ("assistant_threads",), (fx.a,), contract, receipt_sha256=rec
        )

    # Static: private class has no read/job path unless a named contract exists (no UUID).
    with pytest.raises(PrivilegePlanError):
        fx.apply(fx.plan(views=(threads(None),)))
    # Runtime: contract named, but the registered purpose is READ, not PRIVATE.
    with pytest.raises(PrivilegePlanError, match="purpose"):
        fx.apply(fx.plan(views=(threads("joined.private_thread_read"),)))
    fx.run("DROP VIEW sbam.threads_v")  # an unlisted live view is itself a refusal
    unbound = "unbound_" + uuid.uuid4().hex[:8]
    fx.run(f"CREATE ROLE {q(unbound)} LOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS")
    try:
        with pytest.raises(PrivilegePlanError, match="binding"):
            fx.apply(fx.plan(views=(reader_view(fx, unbound),)))
    finally:
        fx.run(f"DROP ROLE {q(unbound)}")
    assert fx.has(fx.a, "assistant_threads", "TRUNCATE")


def test_priv09_unsafe_role_attributes_and_unknown_relation_refused(fx: Fx) -> None:
    flagged = "flagged_" + uuid.uuid4().hex[:8]
    fx.run(f"CREATE ROLE {q(flagged)} LOGIN BYPASSRLS")
    try:
        with pytest.raises(PrivilegePlanError):
            fx.apply(fx.plan(revoke_roles=(flagged,)))
    finally:
        fx.run(f"DROP ROLE {q(flagged)}")
    fx.run(
        "CREATE TABLE sbam.mystery(i int)",
        f"ALTER TABLE sbam.mystery OWNER TO {q(fx.owner)}",
    )
    with pytest.raises(PrivilegePlanError):  # unclassified live relation: fail closed
        fx.apply(fx.plan())
    assert fx.has(fx.a, "assistant_threads", "TRUNCATE")


def test_priv10_missing_barrier_and_regrant_drift_detected(fx: Fx) -> None:
    plan = fx.plan(views=(reader_view(fx),))
    fx.run("DROP POLICY bam_fixed_scope ON sbam.projects")
    with pytest.raises(PrivilegePlanError):
        fx.apply(plan)
    fx.run(
        "CREATE POLICY bam_fixed_scope ON sbam.projects AS RESTRICTIVE FOR ALL TO PUBLIC "
        "USING (tenant_id IS NOT NULL AND tenant_id=(SELECT b.tenant_id "
        "FROM bam_guard.tenant_binding() b)) "
        "WITH CHECK (tenant_id IS NOT NULL AND tenant_id=(SELECT b.tenant_id "
        "FROM bam_guard.tenant_binding() b))"
    )
    fx.apply(plan)
    assert fx.audit(plan) == []
    fx.apply(plan)  # idempotent
    fx.run(f"GRANT SELECT (body) ON sbam.assistant_threads TO {q(fx.a)}")
    assert any("body" in v for v in fx.audit(plan))


def test_priv11_registry_roles_gain_no_guard_authority(fx: Fx) -> None:
    w = fx.world
    fx.apply(fx.plan(views=(reader_view(fx),)))
    for statement in (
        "SELECT * FROM bam_guard.principal_bindings",
        "SELECT bam_guard.retire_principal(1::oid,gen_random_uuid())",
        "SELECT bam_guard.human_command('00000000-0000-0000-0000-000000000001')",
    ):
        connect_raises(w, w.a, statement)


def test_priv12_receipt_mismatch_refuses_changed_view_and_routine(fx: Fx) -> None:
    fx.ensure_view()
    view = reader_view(fx)
    routine = command_routine(fx)
    fx.run(
        "CREATE OR REPLACE VIEW sbam.projects_v WITH (security_barrier=true) AS "
        "SELECT id,name FROM sbam.projects WHERE name<>'zzz'"
    )
    with pytest.raises(PrivilegePlanError, match="receipt"):
        fx.apply(fx.plan(views=(view,)))
    fx.run("DROP VIEW sbam.projects_v")  # routine-only plan: no unlisted live view
    fx.run(
        "CREATE OR REPLACE FUNCTION sbam.project_count() RETURNS bigint LANGUAGE sql "
        "SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS "
        "$$ SELECT count(*)+1 FROM sbam.projects $$"
    )
    with pytest.raises(PrivilegePlanError, match="receipt"):
        fx.apply(fx.plan(routines=(routine,)))
    assert fx.has(fx.a, "projects", "TRUNCATE")


def test_priv13_cross_schema_view_dependencies_refused(fx: Fx) -> None:
    fx.ensure_view()
    fx.run(
        "CREATE SCHEMA private_other",
        "CREATE TABLE private_other.secret(id uuid,v text)",
        f"INSERT INTO private_other.secret VALUES('{P1}','other-private')",
        f"ALTER TABLE private_other.secret OWNER TO {q(fx.owner)}",
        f"ALTER SCHEMA private_other OWNER TO {q(fx.owner)}",
        "CREATE FUNCTION private_other.leak() RETURNS text LANGUAGE sql SECURITY DEFINER "
        "SET search_path=pg_catalog,pg_temp AS $$ SELECT 'definer-out'::text $$",
    )
    try:
        for body in (
            "SELECT p.id,p.name FROM sbam.projects p JOIN private_other.secret s ON s.id=p.id",
            "SELECT id,private_other.leak() AS name FROM sbam.projects",
        ):
            fx.run(f"CREATE OR REPLACE VIEW sbam.projects_v WITH (security_barrier=true) AS {body}")
            with pytest.raises(PrivilegePlanError):
                fx.apply(fx.plan(views=(reader_view(fx),)))
        assert fx.has(fx.a, "projects", "TRUNCATE")
    finally:
        fx.run("DROP SCHEMA private_other CASCADE")


def test_priv14_same_named_forged_barrier_policy_refused(fx: Fx) -> None:
    fx.run(
        "DROP POLICY bam_fixed_scope ON sbam.projects",
        "CREATE POLICY bam_fixed_scope ON sbam.projects AS RESTRICTIVE FOR ALL TO PUBLIC "
        "USING (true) WITH CHECK (true)",
    )
    with pytest.raises(PrivilegePlanError, match="barrier"):
        fx.apply(fx.plan(views=(reader_view(fx),)))
    fx.run(
        "DROP POLICY bam_fixed_scope ON sbam.projects",
        "CREATE POLICY bam_fixed_scope ON sbam.projects AS RESTRICTIVE FOR SELECT TO PUBLIC "
        "USING (tenant_id IS NOT NULL AND tenant_id=(SELECT b.tenant_id "
        "FROM bam_guard.tenant_binding() b))",
    )
    with pytest.raises(PrivilegePlanError, match="barrier"):  # right text, wrong command
        fx.apply(fx.plan(views=(reader_view(fx),)))


def test_priv15_future_owner_function_not_public_executable(fx: Fx) -> None:
    w = fx.world
    make = (
        f"SET ROLE {q(fx.owner)}; "
        "CREATE FUNCTION sbam.{name}() RETURNS int LANGUAGE sql AS 'SELECT 1'; RESET ROLE"
    )

    def can_execute(name: str, role: str) -> bool:
        with w.engine.begin() as conn:
            return bool(
                conn.exec_driver_sql(
                    "SELECT has_function_privilege(%s,%s,'EXECUTE')",
                    (role, f"sbam.{name}()"),
                ).scalar_one()
            )

    fx.run(make.format(name="pre_fn"))
    assert can_execute("pre_fn", fx.a)  # control: the built-in PUBLIC default is real
    plan = fx.plan(views=(reader_view(fx),))
    assert any("global default" in v for v in fx.audit(plan))
    fx.apply(plan)
    fx.run(make.format(name="post_fn"))
    for role in (fx.a, fx.b, fx.cmd, fx.job):
        assert not can_execute("post_fn", role)
    assert not any("default" in v for v in fx.audit(plan))


def test_priv16_exposure_recipient_never_keeps_schema_create(fx: Fx) -> None:
    w = fx.world
    # `a` only receives the exposure (not in revoke_roles) but holds CREATE through PUBLIC.
    assert has_create(fx, fx.a)
    with pytest.raises(PrivilegePlanError, match="audit"):
        fx.apply(
            fx.plan(
                revoke_roles=(fx.b,),
                revoke_public=False,
                default_acl_owners=(),
                views=(reader_view(fx, fx.a),),
            )
        )
    assert has_create(fx, fx.a)  # refusal rolled back
    plan = fx.plan(revoke_roles=(fx.b,), views=(reader_view(fx, fx.a),))
    fx.apply(plan)
    assert not has_create(fx, fx.a)
    connect_raises(w, w.a, "CREATE FUNCTION sbam.wrapper() RETURNS int LANGUAGE sql AS 'SELECT 1'")
    connect_raises(
        w, w.a, "CREATE FUNCTION bam_guard.wrapper() RETURNS int LANGUAGE sql AS 'SELECT 1'"
    )


def has_create(fx: Fx, role: str) -> bool:
    with fx.world.engine.begin() as conn:
        return bool(
            conn.exec_driver_sql(
                "SELECT has_schema_privilege(%s,'sbam','CREATE')", (role,)
            ).scalar_one()
        )


def test_priv17_database_owner_role_refused(fx: Fx) -> None:
    owner_role = "dbown_" + uuid.uuid4().hex[:8]
    name = "dbowned_" + uuid.uuid4().hex[:8]
    with psycopg.connect(fx.world.url, autocommit=True) as root:
        root.execute(f"CREATE ROLE {q(owner_role)} LOGIN NOSUPERUSER NOBYPASSRLS")
        root.execute(f"CREATE DATABASE {q(name)} OWNER {q(owner_role)}")
    try:
        with pytest.raises(PrivilegePlanError, match="own"):
            fx.apply(fx.plan(revoke_roles=(owner_role,)))
    finally:
        with psycopg.connect(fx.world.url, autocommit=True) as root:
            root.execute(f"DROP DATABASE {q(name)}")
            root.execute(f"DROP ROLE {q(owner_role)}")
    assert fx.has(fx.a, "projects", "TRUNCATE")


def test_priv18_project_data_only_through_actor_verified_command(fx: Fx) -> None:
    fx.ensure_view()
    generic_read = RoutineGrant(
        f"{SCHEMA}.project_count()",
        ("projects",),
        (fx.a,),
        RoutineAccess.TENANT_READ,
        "joined.project_command",
        receipt_sha256=receipt(fx, "routine", f"{SCHEMA}.project_count()"),
    )
    with pytest.raises(PrivilegePlanError, match="actor-verified"):
        fx.apply(fx.plan(routines=(generic_read,)))
    no_contract = ViewGrant(
        "projects_v",
        ("id",),
        ("projects",),
        (fx.a,),
        receipt_sha256=receipt(fx, "view", "sbam.projects_v"),
    )
    with pytest.raises(PrivilegePlanError):
        fx.apply(fx.plan(views=(no_contract,)))


def test_priv19_busy_relation_refuses_immediately(fx: Fx) -> None:
    plan = fx.plan(views=(reader_view(fx),))
    with fx.world.engine.begin() as holder:
        holder.exec_driver_sql("LOCK TABLE sbam.projects_v IN ACCESS SHARE MODE")
        with pytest.raises(Exception, match="lock"):
            fx.apply(plan)
    assert fx.has(fx.a, "projects", "TRUNCATE")


OWNER_PERMISSIVE = (
    "CREATE POLICY owner_visibility ON sbam.projects AS PERMISSIVE FOR ALL TO PUBLIC "
    "USING (EXISTS(SELECT 1 FROM bam_guard.tenant_binding()))"
)


def test_priv20_barrier_only_beside_existing_permissive_is_accepted(fx: Fx) -> None:
    w = fx.world
    # Barrier-only shape: restrictive scope + the table's own permissive policy, no identity entry.
    fx.run("DROP POLICY bam_fixed_identity ON sbam.projects", OWNER_PERMISSIVE)
    fx.apply(fx.plan(views=(reader_view(fx),)))
    with w.connect(w.a) as conn:
        assert conn.execute("SELECT name FROM sbam.projects_v").fetchall() == [("pa",)]


def test_priv21_arbitrary_identity_entry_refused(fx: Fx) -> None:
    fx.run(
        "DROP POLICY bam_fixed_identity ON sbam.projects",
        "CREATE POLICY bam_fixed_identity ON sbam.projects AS PERMISSIVE FOR ALL TO PUBLIC "
        "USING (true) WITH CHECK (true)",
    )
    with pytest.raises(PrivilegePlanError, match="identity"):
        fx.apply(fx.plan(views=(reader_view(fx),)))
    assert fx.has(fx.a, "projects", "TRUNCATE")


def test_priv22_positive_entry_beside_other_permissive_refused(fx: Fx) -> None:
    fx.run(OWNER_PERMISSIVE)  # exact identity entry remains, now beside another permissive
    with pytest.raises(PrivilegePlanError, match="permissive"):
        fx.apply(fx.plan(views=(reader_view(fx),)))
    assert fx.has(fx.a, "projects", "TRUNCATE")


def test_priv23_probe_handles_installer_with_explicit_positive_entry_option(
    fx: Fx, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise the barrier-only-default + `positive_entry` installer interface."""
    from sbam_api.tenancy import privilege_repository as repo

    real = install_fixed_tenant_policy

    def wrapper(
        conn: Connection, target: TenantPolicyTarget, *, positive_entry: bool = False
    ) -> None:
        if "positive_entry" in inspect.signature(real).parameters:
            real(conn, target, positive_entry=positive_entry)  # type: ignore[call-arg]
            return
        real(conn, target)
        if not positive_entry:
            conn.exec_driver_sql(
                f'DROP POLICY bam_fixed_identity ON "{target.schema}"."{target.table}"'
            )

    monkeypatch.setattr(repo, "install_fixed_tenant_policy", wrapper)
    fx.apply(fx.plan(views=(reader_view(fx),)))  # fresh table with the exact positive entry
    fx.run("DROP POLICY bam_fixed_identity ON sbam.projects", OWNER_PERMISSIVE)
    fx.apply(fx.plan(views=(reader_view(fx),)))  # barrier-only beside the table's own permissive
    fx.run(
        "CREATE POLICY bam_fixed_identity ON sbam.projects AS PERMISSIVE FOR ALL TO PUBLIC "
        "USING (EXISTS(SELECT 1 FROM bam_guard.tenant_binding())) "
        "WITH CHECK (EXISTS(SELECT 1 FROM bam_guard.tenant_binding()))"
    )
    with pytest.raises(PrivilegePlanError, match="permissive"):  # exact entry, but not fresh
        fx.apply(fx.plan(views=(reader_view(fx),)))
