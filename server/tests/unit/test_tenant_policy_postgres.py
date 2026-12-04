"""Fixed RLS barrier positive/negative and transactional-DDL acceptance in owned PG."""

import uuid

import psycopg
import pytest
from psycopg import sql
from sbam_api.tenancy.tenant_policy_repository import (
    TenantPolicyTarget,
    install_fixed_tenant_policy,
)
from test_fixed_login_security_postgres import A, B, World

pytest_plugins = ("test_fixed_login_security_postgres",)


def _table(world: World, *, install: bool = True) -> TenantPolicyTarget:
    name = "pilot_" + uuid.uuid4().hex[:10]
    target = TenantPolicyTarget("public", name)
    identifier = sql.Identifier("public", name)
    with world.engine.begin() as conn:
        conn.exec_driver_sql(
            sql.SQL("CREATE TABLE {} (id integer PRIMARY KEY,tenant_id uuid,payload text)")
            .format(identifier)
            .as_string()
        )
        conn.exec_driver_sql(
            sql.SQL("INSERT INTO {} VALUES(%s,%s,'A'),(%s,%s,'B'),(3,NULL,'platform')")
            .format(identifier)
            .as_string(),
            (1, A, 2, B),
        )
        conn.exec_driver_sql(
            sql.SQL("ALTER TABLE {} OWNER TO bam_guard_owner").format(identifier).as_string()
        )
        conn.exec_driver_sql(
            sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(identifier).as_string()
        )
        # Negative control: an existing unsafe permissive policy exposes all three rows.
        conn.exec_driver_sql(
            sql.SQL("CREATE POLICY old_bypass ON {} USING(true) WITH CHECK(true)")
            .format(identifier)
            .as_string()
        )
        for role in (world.a.login, world.b.login):
            conn.exec_driver_sql(
                sql.SQL("GRANT SELECT,INSERT,UPDATE,DELETE ON {} TO {}")
                .format(identifier, sql.Identifier(role))
                .as_string()
            )
        if install:
            install_fixed_tenant_policy(conn, target)
    return target


def test_policy_pg01_restrictive_scope_defeats_old_permissive_and_guc(world: World) -> None:
    target = _table(world, install=False)
    table = sql.Identifier(target.schema, target.table)
    with world.connect(world.a) as conn:
        assert conn.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone() == (3,)
    with world.engine.begin() as conn:
        install_fixed_tenant_policy(conn, target)
    for binding, payload in ((world.a, "A"), (world.b, "B")):
        with world.connect(binding) as conn:
            conn.execute("SET app.rls_bypass='on'; SET app.tenant_id='forged'")
            assert conn.execute(sql.SQL("SELECT payload FROM {}").format(table)).fetchall() == [
                (payload,)
            ]
            assert conn.execute(
                sql.SQL("UPDATE {} SET payload=payload||'!' RETURNING tenant_id").format(table)
            ).fetchall() == [(binding.tenant_id,)]


def test_policy_pg02_foreign_null_scope_writes_refuse_and_same_tenant_succeeds(
    world: World,
) -> None:
    target = _table(world)
    table = sql.Identifier(target.schema, target.table)
    for tenant in (B, None):
        with world.connect(world.a) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(sql.SQL("INSERT INTO {} VALUES(4,%s,'bad')").format(table), (tenant,))
    with world.connect(world.a) as conn:
        conn.execute(sql.SQL("INSERT INTO {} VALUES(4,%s,'ok')").format(table), (A,))
    with world.connect(world.a) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(sql.SQL("UPDATE {} SET tenant_id=%s WHERE id=4").format(table), (B,))
    with world.connect(world.a) as conn:
        assert conn.execute(
            sql.SQL("SELECT tenant_id,payload FROM {} WHERE id=4").format(table)
        ).fetchone() == (A, "ok")


def test_policy_pg03_owner_force_and_existing_policy_refusal(world: World) -> None:
    target = _table(world)
    with world.engine.begin() as conn:
        with pytest.raises(ValueError, match="existing fixed policy"):
            install_fixed_tenant_policy(conn, target)
        conn.exec_driver_sql("SET LOCAL ROLE bam_guard_owner")
        # Owner is unmapped and FORCE is on: no implicit owner bypass or NULL wildcard.
        count = conn.exec_driver_sql(
            sql.SQL("SELECT count(*) FROM {}")
            .format(sql.Identifier(target.schema, target.table))
            .as_string()
        ).scalar_one()
        assert count == 0


def test_policy_pg04_install_rollback_preserves_existing_policy_and_data(world: World) -> None:
    target = _table(world, install=False)
    with world.engine.connect() as conn:
        transaction = conn.begin()
        install_fixed_tenant_policy(conn, target)
        transaction.rollback()
        rows = (
            conn.exec_driver_sql(
                "SELECT polname FROM pg_policy WHERE polrelid=to_regclass(%s) ORDER BY polname",
                (target.schema + "." + target.table,),
            )
            .scalars()
            .all()
        )
        assert rows == ["old_bypass"]
    with world.connect(world.a) as conn:
        # Explicit negative control after rollback; not claimed safe for rollout.
        assert conn.execute(
            sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(target.schema, target.table))
        ).fetchone() == (3,)


def test_policy_pg05_busy_writer_refuses_nowait_without_partial_policy(world: World) -> None:
    from sqlalchemy.exc import DBAPIError

    target = _table(world, install=False)
    table = sql.Identifier(target.schema, target.table)
    with world.connect(world.a) as writer:
        writer.execute(sql.SQL("UPDATE {} SET payload='held' WHERE id=1").format(table))
        with pytest.raises(DBAPIError) as caught:
            with world.engine.begin() as conn:
                install_fixed_tenant_policy(conn, target)
        assert getattr(caught.value.orig, "sqlstate", None) == "55P03"
    with world.engine.connect() as conn:
        assert conn.exec_driver_sql(
            "SELECT polname FROM pg_policy WHERE polrelid=to_regclass(%s)",
            (target.schema + "." + target.table,),
        ).scalars().all() == ["old_bypass"]
        assert not conn.exec_driver_sql(
            "SELECT relforcerowsecurity FROM pg_class WHERE oid=to_regclass(%s)",
            (target.schema + "." + target.table,),
        ).scalar_one()


def test_policy_pg06_default_preserves_same_tenant_owner_policy(world: World) -> None:
    target = _table(world, install=False)
    table = sql.Identifier(target.schema, target.table)
    with world.engine.begin() as conn:
        conn.exec_driver_sql(sql.SQL("DROP POLICY old_bypass ON {}").format(table).as_string())
        conn.exec_driver_sql(
            sql.SQL("INSERT INTO {} VALUES(4,%s,'other-owner')").format(table).as_string(), (A,)
        )
        # A narrower existing positive policy must not be ORed with a tenant-only entry.
        conn.exec_driver_sql(
            sql.SQL("CREATE POLICY owner_scope ON {} USING(id=1) WITH CHECK(id=1)")
            .format(table)
            .as_string()
        )
    for installed in (False, True):
        if installed:
            with world.engine.begin() as conn:
                install_fixed_tenant_policy(conn, target)
        with world.connect(world.a) as conn:
            assert conn.execute(
                sql.SQL("SELECT id FROM {} ORDER BY id").format(table)
            ).fetchall() == [(1,)]
            assert (
                conn.execute(
                    sql.SQL("UPDATE {} SET payload='forged' WHERE id=4 RETURNING id").format(table)
                ).fetchall()
                == []
            )
            assert (
                conn.execute(
                    sql.SQL("DELETE FROM {} WHERE id=4 RETURNING id").format(table)
                ).fetchall()
                == []
            )
        with world.connect(world.a) as conn:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(sql.SQL("INSERT INTO {} VALUES(5,%s,'forged')").format(table), (A,))
    with world.engine.connect() as conn:
        assert conn.exec_driver_sql(
            "SELECT polname FROM pg_policy WHERE polrelid=to_regclass(%s) ORDER BY polname",
            (target.schema + "." + target.table,),
        ).scalars().all() == ["bam_fixed_scope", "owner_scope"]
        assert (
            conn.exec_driver_sql(
                sql.SQL("SELECT payload FROM {} WHERE id=4").format(table).as_string()
            ).scalar_one()
            == "other-owner"
        )


def test_policy_pg07_positive_entry_refuses_existing_permissive_atomically(world: World) -> None:
    target = _table(world, install=False)
    with pytest.raises(ValueError, match="refuses existing permissive"):
        with world.engine.begin() as conn:
            install_fixed_tenant_policy(conn, target, positive_entry=True)
    with world.engine.connect() as conn:
        assert conn.exec_driver_sql(
            "SELECT polname FROM pg_policy WHERE polrelid=to_regclass(%s)",
            (target.schema + "." + target.table,),
        ).scalars().all() == ["old_bypass"]


@pytest.mark.parametrize("positive_entry", [False, True])
def test_policy_pg08_fresh_table_defaults_deny_positive_entry_explicit(
    world: World, positive_entry: bool
) -> None:
    target = _table(world, install=False)
    table = sql.Identifier(target.schema, target.table)
    with world.engine.begin() as conn:
        conn.exec_driver_sql(sql.SQL("DROP POLICY old_bypass ON {}").format(table).as_string())
        install_fixed_tenant_policy(conn, target, positive_entry=positive_entry)
    with world.connect(world.a) as conn:
        assert conn.execute(sql.SQL("SELECT id FROM {} ORDER BY id").format(table)).fetchall() == (
            [(1,)] if positive_entry else []
        )
    with world.connect(world.b) as conn:
        assert conn.execute(sql.SQL("SELECT id FROM {} ORDER BY id").format(table)).fetchall() == (
            [(2,)] if positive_entry else []
        )
