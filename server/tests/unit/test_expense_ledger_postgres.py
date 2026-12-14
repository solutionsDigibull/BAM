"""Synthetic private-role, immutable expense and real-lock PostgreSQL verification."""

import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal

import psycopg
import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sbam_api.accounting.ledger.repository import ExpenseResult
from sbam_api.db.migrate import config as _alembic_config
from sbam_api.db.session import make_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from test_expense_ledger import ACCOUNT, FACT, ingest, prepare, statement, submit
from test_metering_ingestion_postgres import configuration, database  # noqa: F401

CURRENT_HEAD = ScriptDirectory.from_config(_alembic_config()).get_current_head()


def seeded(url: str) -> None:
    engine = make_engine(url, poolclass=NullPool)
    try:
        prepare(engine)
        with Session(engine) as s:
            cmd = statement(ingest(s))
            submit(s, cmd)
            s.commit()
    finally:
        engine.dispose()


def test_expense_pg01_actual_private_role_and_atomic_meaning(database: str) -> None:  # noqa: F811
    seeded(database)
    with psycopg.connect(database) as conn:
        for table in (
            "producer_financial_bindings",
            "expense_events",
            "expense_postings",
            "expense_conflicts",
            "expense_outbox",
            "expense_receipts",
        ):
            assert conn.execute(
                "SELECT has_table_privilege('sbam_app',%s,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')",
                ("sbam." + table,),
            ).fetchone() == (False,)
        assert conn.execute("SELECT count(*) FROM sbam.expense_postings").fetchone() == (1,)
        assert conn.execute("SELECT count(*) FROM sbam.expense_outbox").fetchone() == (1,)
        conn.execute("SET ROLE sbam_app")
        assert conn.execute("SELECT current_user").fetchone() == ("sbam_app",)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT * FROM sbam.expense_postings")


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE sbam.expense_postings SET delta=0",
        "DELETE FROM sbam.expense_postings",
        "TRUNCATE sbam.expense_receipts",
        "UPDATE sbam.expense_events SET currency='EUR'",
        "UPDATE sbam.producer_financial_bindings SET verification_sha256='changed'",
        "DELETE FROM sbam.expense_outbox",
    ],
)
def test_expense_pg02_meaning_and_history_cannot_mutate(
    database: str,  # noqa: F811 - imported fixture is registered from sibling test module
    sql: str,
) -> None:
    seeded(database)
    with pytest.raises(psycopg.errors.RaiseException), psycopg.connect(database) as conn:
        conn.execute(sql)


def test_expense_pg03_projection_cannot_commit_without_posting(database: str) -> None:  # noqa: F811
    seeded(database)
    with pytest.raises(psycopg.errors.ForeignKeyViolation), psycopg.connect(database) as conn:
        conn.execute(
            "UPDATE sbam.expense_events SET latest_sequence=2,latest_revision=1,net_amount=2"
        )


def test_expense_pg04_bare_posting_requires_transactional_outbox(
    database: str,  # noqa: F811
) -> None:
    engine = make_engine(database, poolclass=NullPool)
    try:
        prepare(engine)
        with Session(engine) as s:
            observation = ingest(s)
        event_id, posting_id = uuid.uuid4(), uuid.uuid4()
        with pytest.raises(psycopg.errors.ForeignKeyViolation), psycopg.connect(database) as conn:
            conn.execute(
                "INSERT INTO sbam.expense_events(id,financial_account_id,source_generation,"
                "economic_key,tenant_id,attribution,currency,latest_sequence,"
                "latest_revision,net_amount) VALUES(%s,%s,'generation','bare-event',"
                "%s,%s::jsonb,'USD',1,0,1)",
                (
                    event_id,
                    ACCOUNT,
                    FACT.attribution.tenant_id,
                    json.dumps(
                        [
                            str(v) if v else None
                            for v in (
                                FACT.attribution.tenant_id,
                                FACT.attribution.project_id,
                                FACT.attribution.user_id,
                                FACT.attribution.run_id,
                                FACT.attribution.attempt_id,
                            )
                        ]
                    ),
                ),
            )
            conn.execute(
                "INSERT INTO sbam.expense_postings(id,event_id,sequence,source_revision,"
                "observation_id,fingerprint,economic_evidence_sha256,verifier_version,kind,"
                "before_amount,target_amount,delta) VALUES(%s,%s,1,0,%s,%s,%s,"
                "'synthetic/v1','REPORT',0,1,1)",
                (posting_id, event_id, observation, "sha256:" + "a" * 64, "sha256:" + "b" * 64),
            )
    finally:
        engine.dispose()


def test_expense_pg05_concurrent_same_economic_report_posts_once(
    database: str,  # noqa: F811
) -> None:
    engine = make_engine(database, poolclass=NullPool)
    waiter_engine = make_engine(
        database, poolclass=NullPool, connect_args={"application_name": "expense-waiter"}
    )
    try:
        prepare(engine)
        with Session(engine) as s:
            cmd = statement(ingest(s))
        with Session(engine) as first, Session(waiter_engine) as second:
            original = submit(first, cmd)

            def waiter() -> ExpenseResult:
                result = submit(second, cmd)
                second.commit()
                return result

            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(waiter)
                deadline = time.monotonic() + 3
                while True:
                    first.connection().exec_driver_sql("SELECT pg_stat_clear_snapshot()")
                    blocked = (
                        first.connection()
                        .exec_driver_sql(
                            "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                            "WHERE application_name='expense-waiter' "
                            "AND cardinality(pg_blocking_pids(pid))>0)"
                        )
                        .scalar_one()
                    )
                    if blocked:
                        break
                    if future.done():
                        future.result()
                        pytest.fail("waiter completed before lock barrier")
                    assert time.monotonic() < deadline, "no actual expense lock barrier observed"
                    time.sleep(0.01)
                first.commit()
                replay = future.result(timeout=5)
                assert replay.outcome == "REPLAY" and replay.posting_id == original.posting_id
        with psycopg.connect(database) as conn:
            assert conn.execute(
                "SELECT count(*),sum(delta) FROM sbam.expense_postings"
            ).fetchone() == (1, Decimal("1.5"))
    finally:
        waiter_engine.dispose()
        engine.dispose()


def test_expense_pg06_signed_correction_preserves_wide_exact_delta(
    database: str,  # noqa: F811
) -> None:
    engine = make_engine(database, poolclass=NullPool)
    try:
        prepare(engine)
        with Session(engine) as s:
            cmd = replace(
                statement(ingest(s)),
                kind="CREDIT",
                target_amount=Decimal("-9999999999999999.999999999999"),
            )
            submit(s, cmd)
            s.commit()
            correction = replace(
                cmd,
                kind="CORRECTION",
                source_revision=1,
                expected_sequence=1,
                target_amount=Decimal("9999999999999999.999999999999"),
            )
            submit(s, correction)
            s.commit()
        with psycopg.connect(database) as conn:
            assert conn.execute(
                "SELECT delta FROM sbam.expense_postings WHERE sequence=2"
            ).fetchone() == (Decimal("19999999999999999.999999999998"),)
    finally:
        engine.dispose()


def test_expense_pg07_metadata_and_empty_rollback(database: str) -> None:  # noqa: F811
    cfg = configuration(database)
    command.check(cfg)
    command.downgrade(cfg, "0088_price_catalog")
    command.upgrade(cfg, "head")
    command.check(cfg)


def test_expense_pg08_nonempty_rollback_retains_economic_identity(
    database: str,  # noqa: F811
) -> None:
    seeded(database)
    with pytest.raises(RuntimeError, match="nonempty expenses"):
        command.downgrade(configuration(database), "0088_price_catalog")
    with psycopg.connect(database) as conn:
        assert conn.execute("SELECT version_num FROM sbam.alembic_version").fetchone() == (
            CURRENT_HEAD,  # whole downgrade transaction rolled back
        )
        assert conn.execute("SELECT count(*) FROM sbam.expense_postings").fetchone() == (1,)


def test_expense_pg09_quarantine_commits_canonical_statement_and_replays_once(
    database: str,  # noqa: F811
) -> None:
    engine = make_engine(database, poolclass=NullPool)
    try:
        prepare(engine)
        with Session(engine) as s:
            cmd = statement(ingest(s))
            submit(s, cmd)
            s.commit()
            contradictory = replace(cmd, target_amount=Decimal("1.7"))
            first = submit(s, contradictory)
            s.commit()
            repeated = submit(s, contradictory)
            s.commit()
            assert first.outcome == "QUARANTINED" and first.conflict_id == repeated.conflict_id
        with psycopg.connect(database) as conn:
            assert conn.execute("SELECT count(*) FROM sbam.expense_postings").fetchone() == (1,)
            assert conn.execute("SELECT count(*) FROM sbam.expense_conflicts").fetchone() == (1,)
            assert conn.execute("SELECT count(*) FROM sbam.expense_outbox").fetchone() == (2,)
            assert conn.execute("SELECT payload FROM sbam.expense_conflicts").fetchone() == (
                contradictory.canonical_payload(),
            )
    finally:
        engine.dispose()
