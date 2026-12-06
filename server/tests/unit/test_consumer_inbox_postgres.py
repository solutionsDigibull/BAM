"""Owned disposable canonical migration/transaction proof; no shared/live DSN accepted."""

import os
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import psycopg
import pytest
from alembic import command
from psycopg import sql
from sbam_api.consumer_inbox.repository import ConsumerInbox, Delivery
from sbam_api.db.migrate import config
from sbam_api.metering.identity import PhysicalEventKey
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

BEFORE, THIS = "0092_user_sessions", "0093_accounting_inbox"
TENANT = uuid.UUID(int=901)
FACT = Delivery(
    uuid.UUID(int=902),
    PhysicalEventKey(uuid.UUID(int=903), "v1", "event-1"),
    "sha256:" + "a" * 64,
    TENANT,
)
EFFECT = "sha256:" + "b" * 64
SOCKET = "/tmp/bam-inbox-9adc59-socket"  # noqa: S108 - exact owned synthetic selector


def migrate(url: str, action: str, revision: str | None = None) -> None:
    cfg = config()
    cfg.set_main_option(
        "sqlalchemy.url",
        url.replace("postgresql://", "postgresql+psycopg://", 1).replace("%", "%%"),
    )
    if action == "check":
        command.check(cfg)
    else:
        assert revision is not None
        getattr(command, action)(cfg, revision)


@pytest.fixture(scope="module")
def inbox_template() -> Iterator[tuple[str, str]]:
    dsn = os.environ.get("BAM_INBOX_TEST_DSN")
    if not dsn:
        pytest.skip("explicit owned inbox PostgreSQL fixture required")
    parsed = make_url(dsn)
    if (
        parsed.username != "harness_owner"
        or parsed.database != "inbox_control"
        or parsed.host is not None
        or parsed.query != {"host": SOCKET}
    ):
        pytest.fail("only the independently owned inbox qualification fixture is accepted")
    name = "inbox_template_" + uuid.uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as conn:
        assert conn.execute("SELECT current_setting('bam.inbox_fixture',true)").fetchone() == (
            "owned-9adc59",
        )
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        url = parsed.set(database=name).render_as_string(hide_password=False)
        migrate(url, "upgrade", BEFORE)
        yield dsn, name
    finally:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def inbox_db(inbox_template: tuple[str, str]) -> Iterator[str]:
    dsn, template_name = inbox_template
    name = "inbox_case_" + uuid.uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(name), sql.Identifier(template_name)
            )
        )
    try:
        yield make_url(dsn).set(database=name).render_as_string(hide_password=False)
    finally:
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def ready(inbox_db: str) -> Iterator[Engine]:
    migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        conn.execute(
            "INSERT INTO sbam.tenants(id,name,status,row_version) "
            "VALUES(%s,'synthetic','ACTIVE',1)",
            (TENANT,),
        )
        conn.execute(
            "CREATE TABLE sbam.inbox_probe(id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY)"
        )
    engine = create_engine(
        inbox_db.replace("postgresql://", "postgresql+psycopg://", 1),
        poolclass=NullPool,
        hide_parameters=True,
    )
    try:
        yield engine
    finally:
        engine.dispose()


def effect(session: Session) -> str:
    session.execute(text("INSERT INTO sbam.inbox_probe DEFAULT VALUES"))
    return EFFECT


def test_inbox_pg01_full_upgrade_drift_empty_roundtrip_and_no_runtime_grants(inbox_db: str) -> None:
    migrate(inbox_db, "upgrade", THIS)
    migrate(inbox_db, "upgrade", "head")
    migrate(inbox_db, "check")
    migrate(inbox_db, "downgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert THIS in {r[0] for r in conn.execute("SELECT version_num FROM sbam.alembic_version")}
        assert conn.execute("""SELECT count(*) FROM pg_class c CROSS JOIN LATERAL
          aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
          WHERE c.oid IN ('sbam.consumer_receipts'::regclass,'sbam.consumer_conflicts'::regclass)
          AND a.grantee<>c.relowner""").fetchone() == (0,)
    migrate(inbox_db, "downgrade", BEFORE)
    migrate(inbox_db, "upgrade", THIS)
    migrate(inbox_db, "upgrade", "head")
    migrate(inbox_db, "check")


def test_inbox_pg02_pending_cannot_commit_and_no_effect_or_receipt_survives(ready: Engine) -> None:
    with (
        pytest.raises(psycopg.errors.RaiseException, match="incomplete"),
        psycopg.connect(
            str(ready.url).replace("postgresql+psycopg://", "postgresql://", 1)
        ) as conn,
    ):
        conn.execute(
            """INSERT INTO sbam.consumer_receipts(id,consumer_id,source_identity,
          source_fingerprint,tenant_id,state)VALUES(%s,%s,%s,%s,%s,'PENDING')""",
            (uuid.uuid4(), FACT.consumer_id, FACT.source.digest(), FACT.source_fingerprint, TENANT),
        )
        conn.execute("INSERT INTO sbam.inbox_probe DEFAULT VALUES")
    with ready.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM sbam.consumer_receipts")) == 0
        assert conn.scalar(text("SELECT count(*) FROM sbam.inbox_probe")) == 0


def test_inbox_pg03_real_effect_replay_and_nonempty_downgrade_refuses(ready: Engine) -> None:
    with Session(ready) as session, session.begin():
        assert ConsumerInbox(session).consume(FACT, effect).outcome == "APPLIED"
    with Session(ready) as session, session.begin():
        assert ConsumerInbox(session).consume(FACT, effect).outcome == "REPLAY"
    with ready.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM sbam.inbox_probe")) == 1
    with pytest.raises(RuntimeError, match="nonempty"):
        migrate(ready.url.render_as_string(hide_password=False), "downgrade", BEFORE)
    with ready.connect() as conn:
        assert THIS in set(conn.scalars(text("SELECT version_num FROM sbam.alembic_version")))
        assert conn.scalar(text("SELECT count(*) FROM sbam.consumer_receipts")) == 1


def test_inbox_pg04_duplicate_blocks_on_winner_then_replays_without_second_effect(
    ready: Engine,
) -> None:
    started = Event()
    follower_pid: list[int] = []

    def follower() -> str:
        with Session(ready) as session, session.begin():
            session.execute(text("SET LOCAL statement_timeout='5s'"))
            follower_pid.append(session.scalar(text("SELECT pg_backend_pid()")))
            started.set()
            return ConsumerInbox(session).consume(FACT, effect).outcome

    with Session(ready) as first, ThreadPoolExecutor(max_workers=1) as workers:
        first.begin()
        first.execute(text("SET LOCAL statement_timeout='5s'"))
        ConsumerInbox(first).consume(FACT, effect)
        future = workers.submit(follower)
        try:
            assert started.wait(3)
            deadline = time.monotonic() + 3
            blocked = False
            with ready.connect() as observer:
                while time.monotonic() < deadline:
                    blocked = bool(
                        observer.scalar(
                            text("SELECT cardinality(pg_blocking_pids(:pid))>0"),
                            {"pid": follower_pid[0]},
                        )
                    )
                    if blocked:
                        break
                    time.sleep(0.01)
            assert blocked
            first.commit()
            assert future.result(timeout=3) == "REPLAY"
        finally:
            first.rollback()
    with ready.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM sbam.inbox_probe")) == 1


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE sbam.consumer_receipts SET source_fingerprint='sha256:'||repeat('c',64)",
        "DELETE FROM sbam.consumer_receipts",
        "TRUNCATE sbam.consumer_receipts CASCADE",
    ],
)
def test_inbox_pg05_retained_identity_rejects_mutation(ready: Engine, statement: str) -> None:
    from sqlalchemy.exc import DBAPIError

    with Session(ready) as session, session.begin():
        ConsumerInbox(session).consume(FACT, effect)
    with pytest.raises(DBAPIError), ready.begin() as conn:
        conn.execute(text(statement))
    with ready.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM sbam.consumer_receipts")) == 1


def test_inbox_pg06_explicit_default_grants_refused_before_table_creation(inbox_db: str) -> None:
    with psycopg.connect(inbox_db) as conn:
        conn.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA sbam GRANT SELECT ON TABLES TO PUBLIC")
    with pytest.raises(RuntimeError, match="default privileges"):
        migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute(
            "SELECT to_regclass('sbam.consumer_receipts'),version_num FROM sbam.alembic_version"
        ).fetchone() == (None, BEFORE)


def test_inbox_pg07_busy_parent_refuses_atomically(inbox_db: str) -> None:
    from sqlalchemy.exc import OperationalError

    with psycopg.connect(inbox_db) as blocker:
        blocker.execute("LOCK TABLE sbam.tenants IN ROW EXCLUSIVE MODE")
        with pytest.raises(OperationalError, match="lock"):
            migrate(inbox_db, "upgrade", THIS)
    with psycopg.connect(inbox_db) as conn:
        assert conn.execute(
            "SELECT to_regclass('sbam.consumer_receipts'),version_num FROM sbam.alembic_version"
        ).fetchone() == (None, BEFORE)


def test_inbox_pg08_outer_business_rollback_removes_inbox_but_keeps_security_root(
    ready: Engine,
) -> None:
    with Session(ready) as session, session.begin():
        with pytest.raises(ValueError, match="late denial"), session.begin_nested():
            ConsumerInbox(session).consume(FACT, effect)
            raise ValueError("late denial")
        assert session.scalar(text("SELECT count(*) FROM sbam.consumer_receipts")) == 0
        assert session.scalar(text("SELECT count(*) FROM sbam.inbox_probe")) == 0
        # Stand-in for the outer coordinator's committed security-only audit/journal.
        session.execute(text("INSERT INTO sbam.inbox_probe DEFAULT VALUES"))
    with ready.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM sbam.consumer_receipts")) == 0
        assert conn.scalar(text("SELECT count(*) FROM sbam.inbox_probe")) == 1
