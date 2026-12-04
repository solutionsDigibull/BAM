"""Prepared bounded-batch regressions; require the owned fixed-login PG harness."""

import uuid
from collections.abc import Iterator
from dataclasses import replace

import pytest
from psycopg import sql
from sbam_api.tenancy import tenant_barrier_rollout as rollout
from sbam_api.tenancy.tenant_policy_repository import (
    TenantPolicyTarget,
    install_fixed_tenant_policy,
)
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError
from test_fixed_login_security_postgres import A, B, World

pytest_plugins = ("test_fixed_login_security_postgres",)
TARGETS = tuple(TenantPolicyTarget("sbam", name) for name in ("projects", "tenant_system_settings"))


@pytest.fixture
def batch(world: World) -> Iterator[rollout.TenantBarrierBatch]:
    owner = "barrier_owner_" + uuid.uuid4().hex[:8]
    with world.engine.begin() as conn:
        conn.exec_driver_sql(
            sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(owner)).as_string()
        )
        conn.exec_driver_sql("CREATE SCHEMA sbam")
        for target in TARGETS:
            table = sql.Identifier(target.schema, target.table)
            conn.exec_driver_sql(
                sql.SQL("CREATE TABLE {}(id integer PRIMARY KEY,tenant_id uuid)")
                .format(table)
                .as_string()
            )
            conn.exec_driver_sql(
                sql.SQL("INSERT INTO {} VALUES(1,%s),(2,%s)").format(table).as_string(), (A, B)
            )
            conn.exec_driver_sql(
                sql.SQL("ALTER TABLE {} OWNER TO {}")
                .format(table, sql.Identifier(owner))
                .as_string()
            )
            conn.exec_driver_sql(
                sql.SQL("CREATE POLICY old_visibility ON {} USING(true)").format(table).as_string()
            )
            for role in (world.a.login, world.b.login):
                conn.exec_driver_sql(
                    sql.SQL("GRANT SELECT ON {} TO {}")
                    .format(table, sql.Identifier(role))
                    .as_string()
                )
        for role in (world.a.login, world.b.login):
            conn.exec_driver_sql(
                sql.SQL("GRANT USAGE ON SCHEMA sbam TO {}").format(sql.Identifier(role)).as_string()
            )
        prepared = rollout.prepare_tenant_barrier_batch(conn, TARGETS)
    try:
        yield replace(prepared, review_reference="owned-fixture-only", writers_drained=True)
    finally:
        with world.engine.begin() as conn:
            conn.exec_driver_sql("DROP SCHEMA sbam CASCADE")
            conn.exec_driver_sql(sql.SQL("DROP ROLE {}").format(sql.Identifier(owner)).as_string())


def untouched(connection: Connection) -> None:
    assert (
        connection.exec_driver_sql(
            "SELECT count(*) FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid "
            "JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='sbam' AND p.polname='bam_fixed_scope'"
        ).scalar_one()
        == 0
    )
    assert (
        connection.exec_driver_sql(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname='sbam' AND c.relkind='r' "
            "AND (c.relrowsecurity OR c.relforcerowsecurity)"
        ).scalar_one()
        == 0
    )
    assert connection.exec_driver_sql("SELECT count(*) FROM sbam.projects").scalar_one() == 2


def test_rollout_pg01_restrictive_batch_and_outer_rollback(
    world: World, batch: rollout.TenantBarrierBatch
) -> None:
    with world.engine.connect() as conn:
        transaction = conn.begin()
        rollout.apply_tenant_barrier_batch(conn, batch)
        for binding in (world.a, world.b):
            with world.connect(binding) as actor:
                # DDL is uncommitted and locks retained; do not block a test reader on it.
                assert actor.execute("SELECT 1").fetchone() == (1,)
        transaction.rollback()
    with world.engine.begin() as conn:
        untouched(conn)
        rollout.apply_tenant_barrier_batch(conn, batch)
    for binding in (world.a, world.b):
        with world.connect(binding) as actor:
            for target in TARGETS:
                assert actor.execute(
                    sql.SQL("SELECT tenant_id FROM {}").format(
                        sql.Identifier(target.schema, target.table)
                    )
                ).fetchall() == [(binding.tenant_id,)]
    with world.engine.begin() as conn:
        assert (
            conn.exec_driver_sql(
                "SELECT count(*) FROM pg_policy WHERE polname='bam_fixed_identity'"
            ).scalar_one()
            == 0
        )
        with pytest.raises(ValueError, match="existing fixed policy"):
            rollout.apply_tenant_barrier_batch(conn, batch)


def test_rollout_pg02_policy_drift_refuses_without_overwrite(
    world: World, batch: rollout.TenantBarrierBatch
) -> None:
    with world.engine.begin() as conn:
        conn.exec_driver_sql("ALTER POLICY old_visibility ON sbam.projects USING(id=1)")
        with pytest.raises(ValueError, match="metadata changed"):
            rollout.apply_tenant_barrier_batch(conn, batch)
        untouched(conn)
        assert (
            conn.exec_driver_sql(
                "SELECT pg_get_expr(polqual,polrelid) FROM pg_policy "
                "WHERE polrelid='sbam.projects'::regclass AND polname='old_visibility'"
            ).scalar_one()
            == "(id = 1)"
        )


def test_rollout_pg03_second_table_busy_releases_first_lock(
    world: World, batch: rollout.TenantBarrierBatch
) -> None:
    with world.connect(world.a) as blocker:
        blocker.execute("SELECT * FROM sbam.tenant_system_settings")
        with world.engine.begin() as conn:
            with pytest.raises(DBAPIError) as caught:
                rollout.apply_tenant_barrier_batch(conn, batch)
            assert getattr(caught.value.orig, "sqlstate", None) == "55P03"
            with world.engine.begin() as other:
                other.exec_driver_sql("LOCK TABLE sbam.projects IN ACCESS EXCLUSIVE MODE NOWAIT")
            # Probe before SELECT-based checks acquire a fresh AccessShare lock of their own.
            untouched(conn)


def test_rollout_pg04_late_installer_failure_rolls_back_first_policy(
    world: World, batch: rollout.TenantBarrierBatch, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = install_fixed_tenant_policy

    def fail_second(connection: Connection, target: TenantPolicyTarget) -> None:
        if target.table == TARGETS[1].table:
            raise ValueError("synthetic late refusal")
        original(connection, target)

    monkeypatch.setattr(rollout, "install_fixed_tenant_policy", fail_second)
    with world.engine.begin() as conn:
        with pytest.raises(ValueError, match="late refusal"):
            rollout.apply_tenant_barrier_batch(conn, batch)
        untouched(conn)


def test_rollout_pg05_database_identity_refuses_before_ddl(
    world: World, batch: rollout.TenantBarrierBatch
) -> None:
    with world.engine.begin() as conn:
        with pytest.raises(ValueError, match="database identity"):
            rollout.apply_tenant_barrier_batch(
                conn, replace(batch, database_oid=batch.database_oid + 1)
            )
        untouched(conn)
