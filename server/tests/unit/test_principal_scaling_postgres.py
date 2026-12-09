# ruff: noqa: E501
"""Principal scaling on REAL PostgreSQL: ACL size, binding-lookup cost, isolation, rotation, revocation.

Regression guard for the defects measured on 2026-12-07: per-login table grants grew every table's ACL
with the number of principals (pg_class bloated 14x at 1,000, GRANT failed with "row is too big" near
3,000) and `tenant_binding()` scanned that catalogue (~16,300 buffers per call). Tenant privileges now
live on a few shared NOLOGIN groups; logins are individual identities with one INHERIT-only membership.
"""

import os
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from alembic import command
from psycopg import sql
from sbam_api.db.migrate import config as alembic_config
from sbam_api.db.session import make_engine
from sbam_api.tenancy.exposure_specs import all_exposures
from sbam_api.tenancy.principal_registry import retire_principal
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from sbam_api.tenancy.provisioning import (
    install_barriers,
    provision_principal,
    revoke_legacy_runtime,
)
from sbam_api.tenancy.runtime_groups import (
    convert_logins_to_groups,
    ensure_runtime_group,
    runtime_group,
)
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

SOCKET = "/tmp/bam-q-9adc59-socket"  # noqa: S108 - exact owned fixture socket
N = 300  # represented principals (bounded: the 1,000/3,000/10,000 runs are in scripts/perf)
ACTIVE = 5


class Scale:
    def __init__(self, dsn: str, name: str, logins: dict[uuid.UUID, str], rows: int) -> None:
        self.dsn, self.name, self.logins, self.rows = dsn, name, logins, rows

    def root(self) -> "psycopg.Connection[tuple[object, ...]]":
        url = make_url(self.dsn).set(database=self.name)
        return psycopg.connect(url.render_as_string(hide_password=False), autocommit=True)

    def as_login(self, login: str) -> "psycopg.Connection[tuple[object, ...]]":
        url = make_url(self.dsn).set(database=self.name, username=login)
        return psycopg.connect(url.render_as_string(hide_password=False), autocommit=True)


@pytest.fixture(scope="module")
def world() -> Iterator[Scale]:
    dsn = os.environ.get("BAM_FIXED_LOGIN_TEST_DSN")
    if dsn is None:
        pytest.skip("no owned fixed-login qualification DSN")
    base = make_url(dsn)
    if base.host is not None or base.query != {"host": SOCKET} or base.database != "labcontrol":
        pytest.fail("only the explicit owned qualification Unix socket is accepted")
    name = "scaling_" + uuid.uuid4().hex[:10]
    with psycopg.connect(dsn, autocommit=True) as root:
        assert root.execute(
            "SELECT current_setting('bam.fixed_login_fixture',true)"
        ).fetchone() == ("owned-9adc59",)
        for role in ("bam_guard_owner",):
            assert not root.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone()
        root.execute("CREATE ROLE bam_guard_owner NOLOGIN NOSUPERUSER NOBYPASSRLS")
        root.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = base.set(database=name)
    sa_url = url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
    cfg = alembic_config()
    cfg.set_main_option("sqlalchemy.url", sa_url.replace("%", "%%"))
    command.upgrade(cfg, "head")
    engine = make_engine(sa_url, poolclass=NullPool)
    tenants = [uuid.uuid4() for _ in range(N)]
    logins: dict[uuid.UUID, str] = {}
    until = datetime.now(UTC) + timedelta(hours=2)
    rows = 40
    try:
        with engine.begin() as conn:
            install_registry(conn)
            for tenant in tenants:
                conn.exec_driver_sql(
                    "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES(%s,%s,'ACTIVE',1)",
                    (tenant, f"t-{tenant}"),
                )
            for tenant in tenants[:ACTIVE]:
                conn.exec_driver_sql(
                    "INSERT INTO sbam.projects(id,tenant_id,name,state,status,row_version,allow_restricted)"
                    " SELECT gen_random_uuid(),%s,'p'||g,'IDLE','ACTIVE',1,false FROM generate_series(1,%s) g",
                    (tenant, rows),
                )
            install_barriers(conn)
            revoke_legacy_runtime(conn)
            for tenant in tenants:
                binding, _ = provision_principal(
                    conn,
                    tenant_id=tenant,
                    purpose=PrincipalPurpose.READ,
                    generation=1,
                    database=name,
                    valid_until=until,
                    operation_id=uuid.uuid4(),
                )
                logins[tenant] = binding.login
            ensure_runtime_group(conn, PrincipalPurpose.JOB)  # a second group to tamper with
        yield Scale(dsn, name, logins, rows)
    finally:
        engine.dispose()
        with psycopg.connect(dsn, autocommit=True) as root:
            root.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )
            for (role,) in root.execute(
                "SELECT rolname FROM pg_roles WHERE rolname LIKE 'bt\\_%' OR rolname LIKE 'bam\\_rt\\_%' "
                "OR rolname IN ('bam_guard_owner','bam_platform_owner')"
            ).fetchall():
                root.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))


def test_scale01_table_acls_do_not_grow_with_the_number_of_principals(world: Scale) -> None:
    with world.root() as conn:
        longest = conn.execute(
            "SELECT max(cardinality(relacl)) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='sbam'"
        ).fetchone()
        assert longest is not None and longest[0] is not None
        assert int(str(longest[0])) <= 8, (
            f"ACL has {longest[0]} items for {N} principals"
        )  # owner + a few groups
        # and nothing was granted to a tenant login directly
        direct = conn.execute(
            "SELECT count(*) FROM pg_class c, aclexplode(c.relacl) a JOIN pg_roles r ON r.oid=a.grantee "
            "WHERE r.rolname LIKE 'bt\\_%'"
        ).fetchone()
        assert direct == (0,)
        pages = conn.execute("SELECT pg_relation_size('pg_class')/8192").fetchone()
        assert (
            pages is not None and int(str(pages[0])) < 200
        )  # was 16,288 pages at 1,000 principals


def test_scale02_binding_lookup_reads_a_constant_handful_of_buffers(world: Scale) -> None:
    tenant, login = next(iter(world.logins.items()))
    with world.as_login(login) as conn:
        conn.execute(
            "SELECT * FROM bam_guard.tenant_binding()"
        )  # warm: first call loads catalog caches
        plan = "\n".join(
            str(r[0])
            for r in conn.execute(
                "EXPLAIN (ANALYZE, BUFFERS, COSTS OFF) SELECT * FROM bam_guard.tenant_binding()"
            )
        )
        found = [int(str(m)) for m in re.findall(r"shared hit=(\d+)", plan)]
        assert found and max(found) <= 250, plan  # was ~16,300 per call at 1,000 principals
        assert conn.execute("SELECT tenant_id FROM bam_guard.tenant_binding()").fetchone() == (
            tenant,
        )


def test_scale03_each_login_sees_only_its_own_tenant_among_many(world: Scale) -> None:
    tenants = list(world.logins)
    for tenant in tenants[:ACTIVE]:
        with world.as_login(world.logins[tenant]) as conn:
            count = conn.execute("SELECT count(*) FROM sbam.projects").fetchone()
            tenants_seen = conn.execute("SELECT DISTINCT tenant_id FROM sbam.projects").fetchall()
            assert count == (world.rows,) and tenants_seen == [(tenant,)]
    with world.as_login(world.logins[tenants[ACTIVE + 3]]) as conn:  # represented, no data
        assert conn.execute("SELECT count(*) FROM sbam.projects").fetchone() == (0,)


def test_scale04_rotation_and_revocation_at_scale(world: Scale) -> None:
    tenant = next(iter(world.logins))
    old = world.logins[tenant]
    with world.root() as conn:
        engine_url = make_url(world.dsn).set(database=world.name, drivername="postgresql+psycopg")
        engine = make_engine(engine_url.render_as_string(hide_password=False), poolclass=NullPool)
        try:
            with engine.begin() as sa:
                new_binding, _ = provision_principal(
                    sa,
                    tenant_id=tenant,
                    purpose=PrincipalPurpose.READ,
                    generation=2,
                    database=world.name,
                    valid_until=datetime.now(UTC) + timedelta(hours=1),
                    operation_id=uuid.uuid4(),
                )
            oid = conn.execute("SELECT oid FROM pg_roles WHERE rolname=%s", (old,)).fetchone()
            assert oid is not None
            with engine.begin() as sa:
                retire_principal(sa, role_oid=int(str(oid[0])), operation_id=uuid.uuid4())
        finally:
            engine.dispose()
    with world.as_login(old) as conn:  # revoked: the barrier now denies every row
        assert conn.execute("SELECT count(*) FROM sbam.projects").fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM bam_guard.tenant_binding()").fetchone() == (0,)
    with world.as_login(new_binding.login) as conn:  # the new generation is the same tenant, alone
        assert conn.execute("SELECT count(*) FROM sbam.projects").fetchone() == (world.rows,)


@pytest.mark.parametrize(
    "tamper",
    [
        "wrong_group",
        "second_group",
        "group_can_login",
        "group_bypassrls",
        "login_owns_object",
        "set_option",
    ],
)
def test_scale05_an_unsafe_membership_or_ownership_denies_the_binding(
    world: Scale, tamper: str
) -> None:
    """The login's identity is only honoured while it holds exactly its own inert group."""
    tenant = list(world.logins)[
        ACTIVE
        + 10
        + [
            "wrong_group",
            "second_group",
            "group_can_login",
            "group_bypassrls",
            "login_owns_object",
            "set_option",
        ].index(tamper)
    ]
    login = world.logins[tenant]
    group = runtime_group(PrincipalPurpose.READ)
    other = runtime_group(PrincipalPurpose.JOB)
    with world.root() as root:
        assert (
            root.execute("SELECT count(*) FROM bam_guard.tenant_binding()").fetchone() is not None
        )
        try:
            if tamper == "wrong_group":
                root.execute(
                    sql.SQL("REVOKE {} FROM {}").format(
                        sql.Identifier(group), sql.Identifier(login)
                    )
                )
                root.execute(
                    sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET FALSE").format(
                        sql.Identifier(other), sql.Identifier(login)
                    )
                )
            elif tamper == "second_group":
                root.execute(
                    sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET FALSE").format(
                        sql.Identifier(other), sql.Identifier(login)
                    )
                )
            elif tamper == "group_can_login":
                root.execute(sql.SQL("ALTER ROLE {} LOGIN").format(sql.Identifier(group)))
            elif tamper == "group_bypassrls":
                root.execute(sql.SQL("ALTER ROLE {} BYPASSRLS").format(sql.Identifier(group)))
            elif tamper == "login_owns_object":
                root.execute(
                    sql.SQL("CREATE SCHEMA scale_owned AUTHORIZATION {}").format(
                        sql.Identifier(login)
                    )
                )
            else:  # SET option would allow SET ROLE: current_user could differ from session_user
                root.execute(
                    sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET TRUE").format(
                        sql.Identifier(group), sql.Identifier(login)
                    )
                )
            with world.as_login(login) as conn:
                assert conn.execute(
                    "SELECT count(*) FROM bam_guard.tenant_binding()"
                ).fetchone() == (0,)
                assert conn.execute("SELECT count(*) FROM sbam.projects").fetchone() == (0,)
            # and every OTHER login is unaffected unless the shared group itself was damaged
        finally:
            if tamper in ("group_can_login",):
                root.execute(sql.SQL("ALTER ROLE {} NOLOGIN").format(sql.Identifier(group)))
            if tamper == "group_bypassrls":
                root.execute(sql.SQL("ALTER ROLE {} NOBYPASSRLS").format(sql.Identifier(group)))
            if tamper == "login_owns_object":
                root.execute("DROP SCHEMA IF EXISTS scale_owned")
            root.execute(
                sql.SQL("REVOKE {} FROM {}").format(sql.Identifier(other), sql.Identifier(login))
            )
            root.execute(
                sql.SQL("REVOKE {} FROM {}").format(sql.Identifier(group), sql.Identifier(login))
            )
            root.execute(
                sql.SQL("GRANT {} TO {} WITH INHERIT TRUE, SET FALSE").format(
                    sql.Identifier(group), sql.Identifier(login)
                )
            )


def test_scale06_a_login_can_never_assume_the_group_identity(world: Scale) -> None:
    login = world.logins[list(world.logins)[1]]
    group = runtime_group(PrincipalPurpose.READ)
    with world.as_login(login) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(group)))
        who = conn.execute("SELECT session_user, current_user").fetchone()
        assert who == (login, login)  # privileges inherited, identity never swapped
        with pytest.raises(psycopg.errors.InsufficientPrivilege):  # and no table the purpose lacks
            conn.execute("SELECT count(*) FROM bam_guard.principal_bindings")


def _unused(_: Any) -> None:  # pragma: no cover - keep typing import honest
    return None


def test_scale07_an_environment_provisioned_the_old_way_converts_without_changing_access(
    world: Scale,
) -> None:
    """Logins that hold their own table grants (the old model) keep working through the conversion and
    end up with no direct grants. Built on a throwaway tenant so the shared world is untouched."""
    tenant = uuid.uuid4()
    login = "bt_" + tenant.hex + "_r9"
    url = make_url(world.dsn).set(database=world.name, drivername="postgresql+psycopg")
    engine = make_engine(url.render_as_string(hide_password=False), poolclass=NullPool)
    try:
        with engine.begin() as sa:
            sa.exec_driver_sql(
                "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES(%s,%s,'ACTIVE',1)",
                (tenant, f"legacy-{tenant}"),
            )
            sa.exec_driver_sql(
                "INSERT INTO sbam.projects(id,tenant_id,name,state,status,row_version,allow_restricted)"
                " VALUES(gen_random_uuid(),%s,'legacy','IDLE','ACTIVE',1,false)",
                (tenant,),
            )
            sa.exec_driver_sql(
                sql.SQL(
                    "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE "
                    "NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 8"
                )
                .format(sql.Identifier(login))
                .as_string()
            )
            oid = sa.exec_driver_sql(
                "SELECT oid FROM pg_roles WHERE rolname=%s", (login,)
            ).scalar_one()
            sa.exec_driver_sql(
                "INSERT INTO bam_guard.principal_bindings(role_oid,role_name,tenant_id,"
                "credential_generation,purpose,state,valid_until,last_operation_id) "
                "VALUES(%s,%s,%s,9,'read','ACTIVE',now()+interval '1 hour',%s)",
                (oid, login, tenant, uuid.uuid4()),
            )
            # the OLD model, written out: usage + execute + every table privilege straight to the login
            sa.exec_driver_sql(
                sql.SQL("GRANT USAGE ON SCHEMA bam_guard, sbam TO {}")
                .format(sql.Identifier(login))
                .as_string()
            )
            sa.exec_driver_sql(
                sql.SQL("GRANT EXECUTE ON FUNCTION bam_guard.tenant_binding() TO {}")
                .format(sql.Identifier(login))
                .as_string()
            )
            for name, exposure in sorted(all_exposures().items()):
                privileges = exposure.for_purpose(PrincipalPurpose.READ)
                if privileges:
                    sa.exec_driver_sql(
                        sql.SQL("GRANT {} ON TABLE {} TO {}")
                        .format(
                            sql.SQL(", ").join(sql.SQL(p) for p in privileges),
                            sql.Identifier("sbam", name),
                            sql.Identifier(login),
                        )
                        .as_string()
                    )
            # the legacy login is NOT in a group yet: its binding must be refused only because of the
            # membership rule (none) or accepted (zero memberships is allowed); access is its own grants
        with world.as_login(login) as conn:
            assert conn.execute("SELECT count(*) FROM sbam.projects").fetchone() == (1,)
        with engine.begin() as sa:
            assert convert_logins_to_groups(sa) >= 1
            assert convert_logins_to_groups(sa) >= 1  # idempotent
        with world.root() as root:
            direct = root.execute(
                "SELECT count(*) FROM pg_class c, aclexplode(c.relacl) a JOIN pg_roles r ON r.oid=a.grantee "
                "WHERE r.rolname=%s",
                (login,),
            ).fetchone()
            assert direct == (0,)  # nothing is granted to the login directly any more
        with world.as_login(login) as conn:  # the same access, now inherited from the shared group
            assert conn.execute("SELECT count(*) FROM sbam.projects").fetchone() == (1,)
            assert conn.execute("SELECT tenant_id FROM bam_guard.tenant_binding()").fetchone() == (
                tenant,
            )
    finally:
        engine.dispose()
