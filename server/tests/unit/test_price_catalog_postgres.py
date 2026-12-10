"""Actual-role, immutable-history and concurrency checks on owned synthetic PG only."""

import time
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sbam_api.accounting.repository import PriceCatalog
from sbam_api.db.migrate import config as _alembic_config
from sbam_api.db.session import make_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from test_metering_ingestion_postgres import configuration, database  # noqa: F401
from test_metering_pricing import BINDING, PRICE
from test_price_catalog import ATTEMPT, AUTH, prepare

CURRENT_HEAD = ScriptDirectory.from_config(_alembic_config()).get_current_head()


def seeded(url: str) -> None:
    engine = make_engine(url, poolclass=NullPool)
    try:
        prepare(engine)
        with Session(engine) as s:
            PriceCatalog(s).publish(PRICE)
            s.commit()
            PriceCatalog(s).capture_dispatch(ATTEMPT, BINDING, lambda _: AUTH)
            s.commit()
    finally:
        engine.dispose()


def test_catalog_pg01_actual_app_role_has_no_finance_access(database: str) -> None:  # noqa: F811
    seeded(database)
    with psycopg.connect(database) as conn:
        for table in ("financial_accounts", "usage_price_versions", "dispatch_price_bindings"):
            assert conn.execute(
                "SELECT has_table_privilege('sbam_app',%s,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')",
                ("sbam." + table,),
            ).fetchone() == (False,)
        conn.execute("SET ROLE sbam_app")
        assert conn.execute("SELECT current_user").fetchone() == ("sbam_app",)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT * FROM sbam.usage_price_versions")


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE sbam.financial_accounts SET provider='replacement'",
        "DELETE FROM sbam.financial_accounts",
        "TRUNCATE sbam.dispatch_price_bindings",
        "UPDATE sbam.usage_price_versions SET currency='EUR'",
        "DELETE FROM sbam.usage_price_versions",
        "UPDATE sbam.dispatch_price_bindings SET tenant_id=NULL",
    ],
)
def test_catalog_pg02_retained_history_refuses_mutation(
    database: str,  # noqa: F811 - imported fixture is registered from sibling test module
    statement: str,
) -> None:
    seeded(database)
    # Since 0094 a TRUNCATE of the referenced bindings table is refused by PostgreSQL itself
    # (FeatureNotSupported: it is a foreign-key target); every other mutation hits the trigger.
    refusals = (psycopg.errors.RaiseException, psycopg.errors.FeatureNotSupported)
    with pytest.raises(refusals), psycopg.connect(database) as conn:
        conn.execute(statement)


def test_catalog_pg03_schema_metadata_and_empty_rollback(database: str) -> None:  # noqa: F811
    cfg = configuration(database)
    command.check(cfg)
    command.downgrade(cfg, "0087_metering_ingress")
    command.upgrade(cfg, "head")
    command.check(cfg)


def test_catalog_pg04_nonempty_rollback_refuses_and_retains(database: str) -> None:  # noqa: F811
    seeded(database)
    with pytest.raises(RuntimeError, match="nonempty catalog"):
        command.downgrade(configuration(database), "0087_metering_ingress")
    with psycopg.connect(database) as conn:
        assert conn.execute("SELECT version_num FROM sbam.alembic_version").fetchone() == (
            CURRENT_HEAD,  # whole downgrade transaction rolled back
        )
        assert conn.execute("SELECT count(*) FROM sbam.dispatch_price_bindings").fetchone() == (1,)


def test_catalog_pg05_concurrent_same_attempt_returns_original_binding(
    database: str,  # noqa: F811
) -> None:
    engine = make_engine(database, poolclass=NullPool)
    waiter_engine = make_engine(
        database, poolclass=NullPool, connect_args={"application_name": "catalog-waiter"}
    )
    try:
        prepare(engine)
        with Session(engine) as s:
            PriceCatalog(s).publish(PRICE)
            s.commit()
        with Session(engine) as first, Session(waiter_engine) as second:
            PriceCatalog(first).capture_dispatch(ATTEMPT, BINDING, lambda _: AUTH)

            def waiter() -> None:
                assert (
                    PriceCatalog(second).capture_dispatch(ATTEMPT, BINDING, lambda _: AUTH) == AUTH
                )
                second.commit()

            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(waiter)
                deadline = time.monotonic() + 3
                while True:
                    # Statistics snapshots can otherwise hide a backend first seen mid-transaction.
                    first.connection().exec_driver_sql("SELECT pg_stat_clear_snapshot()")
                    blocked = (
                        first.connection()
                        .exec_driver_sql(
                            "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                            "WHERE application_name='catalog-waiter' "
                            "AND cardinality(pg_blocking_pids(pid))>0)"
                        )
                        .scalar_one()
                    )
                    if blocked:
                        break
                    if future.done():
                        # Preserve the waiter exception instead of reporting only a timeout.
                        future.result()
                        pytest.fail("second attempt completed before the blocking barrier")
                    assert time.monotonic() < deadline, "no actual PG blocking barrier observed"
                    time.sleep(0.01)
                first.commit()
                future.result(timeout=5)
        with psycopg.connect(database) as conn:
            assert conn.execute("SELECT count(*) FROM sbam.dispatch_price_bindings").fetchone() == (
                1,
            )
    finally:
        waiter_engine.dispose()
        engine.dispose()
