"""Synthetic scratch PostgreSQL ingress invariants; no live DSN or provider call."""

import contextlib
import os
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql
from sbam_api.db.migrate import config
from sbam_api.db.session import make_engine
from sbam_api.identity.models import Tenant
from sbam_api.metering.models import MeteringProducer, UsageObservation
from sbam_api.metering.repository import IngestResult
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from test_metering_ingestion import FACT, OTHER, PRODUCER, A, B, repository

DSN = os.environ.get("SCHEMA_CHECK_TEST_DSN")

from alembic.script import ScriptDirectory  # noqa: E402
from sbam_api.db.migrate import config as _alembic_config  # noqa: E402

CURRENT_HEAD = ScriptDirectory.from_config(_alembic_config()).get_current_head()


def configuration(url: str) -> Config:
    cfg = config()
    cfg.set_main_option(
        "sqlalchemy.url",
        url.replace("postgresql://", "postgresql+psycopg://", 1).replace("%", "%%"),
    )
    return cfg


@pytest.fixture
def database() -> Iterator[str]:
    """A migrated scratch database. The tests built on it assert what the legacy runtime role
    `sbam_app` can NOT do, which only means something if that role existed when the migrations ran.
    A bare instance (CI's service container) has none, so a SYNTHETIC restricted role is created
    first and removed again afterwards, and only if this fixture created it."""
    if DSN is None:
        pytest.skip("SCHEMA_CHECK_TEST_DSN names no owned scratch PostgreSQL")
    name = "metering_" + uuid.uuid4().hex[:12]
    created_role = False
    with psycopg.connect(DSN, autocommit=True) as conn:
        if conn.execute("SELECT to_regrole('sbam_app') IS NULL").fetchone() == (True,):
            conn.execute(
                "CREATE ROLE sbam_app NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE"
            )
            created_role = True
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = make_url(DSN).set(database=name).render_as_string(hide_password=False)
    try:
        command.upgrade(configuration(url), "head")
        yield url
    finally:
        with psycopg.connect(DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
            if created_role:
                with contextlib.suppress(psycopg.errors.DependentObjectsStillExist):
                    conn.execute("DROP ROLE sbam_app")


def prepare(url: str) -> None:
    engine = make_engine(url, poolclass=NullPool)
    try:
        with Session(engine) as s:
            s.add_all([Tenant(id=t, name=str(t), row_version=1, status="ACTIVE") for t in (A, B)])
            s.add_all(
                [
                    MeteringProducer(
                        id=p,
                        source_system="provider",
                        account_ref=str(p),
                        stream_name="responses",
                        enabled=True,
                    )
                    for p in (PRODUCER, OTHER)
                ]
            )
            s.commit()
    finally:
        engine.dispose()


def accepted(url: str) -> None:
    prepare(url)
    engine = make_engine(url, poolclass=NullPool)
    try:
        with Session(engine) as s:
            assert repository(s).ingest(FACT).outcome == "ACCEPTED"
            s.commit()
            result = repository(s).ingest(
                replace(FACT, attribution=replace(FACT.attribution, tenant_id=B))
            )
            assert result.outcome == "QUARANTINED"
            s.commit()
    finally:
        engine.dispose()


def test_ingress_pg01_private_role_and_committed_conflict(database: str) -> None:
    accepted(database)
    with psycopg.connect(database) as conn:
        for table in (
            "metering_producers",
            "usage_observations",
            "usage_conflicts",
            "metering_outbox",
        ):
            assert conn.execute(
                "SELECT has_table_privilege('sbam_app',%s,'SELECT')", ("sbam." + table,)
            ).fetchone() == (False,)
        assert conn.execute("SELECT count(*) FROM sbam.usage_observations").fetchone() == (1,)
        assert conn.execute("SELECT count(*) FROM sbam.usage_conflicts").fetchone() == (1,)
        assert conn.execute("SELECT count(*) FROM sbam.metering_outbox").fetchone() == (2,)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE sbam.usage_observations SET payload='{}'::jsonb",
        "DELETE FROM sbam.usage_observations",
        "TRUNCATE sbam.usage_conflicts",
        "UPDATE sbam.usage_conflicts SET reason='PAYLOAD_CONFLICT'",
        "UPDATE sbam.metering_producers SET account_ref='new-account'",
        "DELETE FROM sbam.metering_producers",
        "UPDATE sbam.metering_outbox SET kind='OBSERVATION_QUARANTINED'",
    ],
)
def test_ingress_pg02_immutable_source_fact_and_outbox(database: str, statement: str) -> None:
    accepted(database)
    with pytest.raises(psycopg.Error), psycopg.connect(database) as conn:
        conn.execute(statement)


def test_ingress_pg03_concurrent_redelivery_commits_one_fact(database: str) -> None:
    prepare(database)
    engine = make_engine(database, poolclass=NullPool)
    try:
        with Session(engine) as first, Session(engine) as second:
            original = repository(first).ingest(FACT)
            pid = second.connection().exec_driver_sql("SELECT pg_backend_pid()").scalar_one()

            def waiter() -> IngestResult:
                result = repository(second).ingest(FACT)
                second.commit()
                return result

            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(waiter)
                deadline = time.monotonic() + 3
                while (
                    first.connection()
                    .exec_driver_sql("SELECT cardinality(pg_blocking_pids(%s))>0", (pid,))
                    .scalar_one()
                    is not True
                ):
                    assert (
                        time.monotonic() < deadline
                    ), "duplicate insert did not reach lock barrier"
                    time.sleep(0.01)
                first.commit()
                replay = future.result(timeout=5)
                assert (
                    replay.outcome == "REPLAY" and replay.observation_id == original.observation_id
                )
        with psycopg.connect(database) as conn:
            assert conn.execute("SELECT count(*) FROM sbam.usage_observations").fetchone() == (1,)
            assert conn.execute("SELECT count(*) FROM sbam.metering_outbox").fetchone() == (1,)
    finally:
        engine.dispose()


def test_ingress_pg04_bare_fact_cannot_commit_without_outbox(database: str) -> None:
    prepare(database)
    engine = make_engine(database, poolclass=NullPool)
    try:
        with pytest.raises(IntegrityError) as error, Session(engine) as s:
            values = repository(s)._values(FACT)
            s.add(UsageObservation(**values, tenant_id=A, attempt_id=FACT.attribution.attempt_id))
            s.commit()
        assert isinstance(error.value.__cause__, psycopg.errors.ForeignKeyViolation)
    finally:
        engine.dispose()


def test_ingress_pg05_schema_and_empty_rollback(database: str) -> None:
    cfg = configuration(database)
    command.check(cfg)
    command.downgrade(cfg, "0086_object_source_scope")
    command.upgrade(cfg, "head")
    command.check(cfg)


def test_ingress_pg06_nonempty_namespace_refuses_downgrade(database: str) -> None:
    prepare(database)
    with pytest.raises(RuntimeError, match="nonempty ingress"):
        command.downgrade(configuration(database), "0086_object_source_scope")
    with psycopg.connect(database) as conn:
        assert conn.execute("SELECT version_num FROM sbam.alembic_version").fetchone() == (
            CURRENT_HEAD,  # whole downgrade transaction rolled back
        )
