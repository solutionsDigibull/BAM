"""Actual ledger/inbox SQL composition with synthetic economic verification, SQLite only."""

import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sbam_api.accounting.expenses import ExpenseStatement
from sbam_api.accounting.ledger.models import (
    ExpenseOutbox,
    ExpensePosting,
    ExpenseReceipt,
)
from sbam_api.consumer_inbox.models import ConsumerReceipt
from sbam_api.consumer_inbox.repositories.expense_source import (
    ExpenseConsumerConfig,
    ExpenseInboxAdapter,
    ExpenseSourceError,
    RetainedExpense,
)
from sbam_api.consumer_inbox.repository import InboxError
from sbam_api.db.base import Base
from sbam_api.metering.identity import Attribution
from sbam_api.metering.models import UsageObservation
from sqlalchemy import Engine, event, func, select, text, update
from sqlalchemy.orm import Session
from test_expense_ledger import ACCOUNT, FACT, ingest, statement, submit
from test_metering_ingestion import OTHER, A, B

pytest_plugins = ("test_expense_ledger",)
CONFIG = ExpenseConsumerConfig(uuid.UUID(int=411), A, ACCOUNT)


@pytest.fixture
def adapter_db(db: Engine) -> Iterator[Engine]:
    @event.listens_for(db, "connect")
    def manual_transaction(connection: object, _record: object) -> None:
        connection.isolation_level = None  # type: ignore[attr-defined]

    @event.listens_for(db, "begin")
    def begin(connection: object) -> None:
        connection.exec_driver_sql("BEGIN")  # type: ignore[attr-defined]

    Base.metadata.create_all(
        db,
        tables=[
            Base.metadata.tables["sbam." + name]
            for name in ("consumer_receipts", "consumer_conflicts")
        ],
    )
    with db.begin() as connection:
        connection.execute(
            text("CREATE TABLE projection_probe(posting_id TEXT PRIMARY KEY, amount TEXT NOT NULL)")
        )
    yield db


def posted(db: Engine) -> tuple[uuid.UUID, uuid.UUID, ExpenseStatement]:
    with Session(db) as session:
        command = statement(ingest(session))
        result = submit(session, command)
        session.commit()
        assert result.posting_id is not None
        outbox_id = session.scalar(
            select(ExpenseOutbox.id).where(ExpenseOutbox.posting_id == result.posting_id)
        )
        assert outbox_id is not None
        return result.posting_id, outbox_id, command


def project(session: Session, source: RetainedExpense) -> str:
    session.execute(
        text("INSERT INTO projection_probe(posting_id,amount) VALUES (:id,:amount)"),
        {"id": str(source.posting_id), "amount": str(source.delta)},
    )
    return source.fingerprint()


def test_expense_adapter_t01_retained_posting_is_applied_once(adapter_db: Engine) -> None:
    posting_id, outbox_id, _ = posted(adapter_db)
    for expected in ("APPLIED", "REPLAY"):
        with Session(adapter_db) as session, session.begin():
            result = ExpenseInboxAdapter(session, CONFIG).consume(outbox_id, project)
            assert result.outcome == expected
    with Session(adapter_db) as session:
        assert session.scalar(text("SELECT posting_id FROM projection_probe")) == str(posting_id)
        assert session.scalar(select(func.count()).select_from(ConsumerReceipt)) == 1


def test_expense_adapter_t02_corroboration_and_transport_do_not_repeat_effect(
    adapter_db: Engine,
) -> None:
    posting_id, outbox_id, command = posted(adapter_db)
    with Session(adapter_db) as session, session.begin():
        original = ExpenseInboxAdapter(session, CONFIG).consume(outbox_id, project)
    with Session(adapter_db) as session:
        wrapper = replace(FACT, key=replace(FACT.key, producer_id=OTHER))
        observation_id = ingest(session, wrapper)
        replay = submit(session, replace(command, observation_id=observation_id), wrapper)
        assert replay.posting_id == posting_id and replay.outcome == "REPLAY"
        session.execute(update(ExpenseOutbox).values(attempts=5, dispatched_at=datetime.now(UTC)))
        session.commit()
    with Session(adapter_db) as session, session.begin():
        replayed = ExpenseInboxAdapter(session, CONFIG).consume(outbox_id, project)
        assert replayed.outcome == "REPLAY" and replayed.receipt_id == original.receipt_id
        assert session.scalar(select(func.count()).select_from(ExpenseReceipt)) == 2
        assert session.scalar(text("SELECT count(*) FROM projection_probe")) == 1


def test_expense_adapter_t03_later_correction_cannot_change_old_delivery_fingerprint(
    adapter_db: Engine,
) -> None:
    _, first_outbox, command = posted(adapter_db)
    with Session(adapter_db) as session, session.begin():
        first = ExpenseInboxAdapter(session, CONFIG).consume(first_outbox, project)
    with Session(adapter_db) as session:
        correction = replace(
            command,
            source_revision=2,
            expected_sequence=1,
            target_amount=Decimal("1.2"),
            kind="CORRECTION",
        )
        corrected = submit(session, correction)
        session.commit()
        next_outbox = session.scalar(
            select(ExpenseOutbox.id).where(ExpenseOutbox.posting_id == corrected.posting_id)
        )
        assert next_outbox is not None
    with Session(adapter_db) as session, session.begin():
        adapter = ExpenseInboxAdapter(session, CONFIG)
        assert adapter.consume(first_outbox, project).outcome == "REPLAY"
        assert adapter.consume(next_outbox, project).outcome == "APPLIED"
        assert adapter.consume(first_outbox, project).receipt_id == first.receipt_id
        amounts = session.scalars(text("SELECT amount FROM projection_probe")).all()
        assert sum((Decimal(value) for value in amounts), Decimal(0)) == Decimal("1.2")


@pytest.mark.parametrize(
    "config",
    [replace(CONFIG, tenant_id=B), replace(CONFIG, financial_account_id=uuid.UUID(int=419))],
)
def test_expense_adapter_t04_wrong_configured_scope_never_rebinds_source(
    adapter_db: Engine, config: ExpenseConsumerConfig
) -> None:
    _, outbox_id, _ = posted(adapter_db)
    with Session(adapter_db) as session, session.begin():
        with pytest.raises(ExpenseSourceError, match="unavailable"):
            ExpenseInboxAdapter(session, config).consume(outbox_id, project)
        assert session.scalar(select(func.count()).select_from(ConsumerReceipt)) == 0


@pytest.mark.parametrize("corruption", ["receipt", "fingerprint", "raw", "baseline"])
def test_expense_adapter_t05_corrupted_evidence_never_reaches_effect(
    adapter_db: Engine, corruption: str
) -> None:
    posting_id, outbox_id, _ = posted(adapter_db)
    # SQLite deliberately has no PG immutable triggers: attack the source reader's own checks.
    with Session(adapter_db) as session, session.begin():
        if corruption == "receipt":
            session.execute(text("DELETE FROM expense_receipts"))
        elif corruption == "fingerprint":
            session.execute(update(ExpensePosting).values(fingerprint="sha256:" + "f" * 64))
        elif corruption == "raw":
            session.execute(update(UsageObservation).values(fingerprint="sha256:" + "f" * 64))
        else:
            session.execute(
                update(ExpensePosting)
                .where(ExpensePosting.id == posting_id)
                .values(before_amount=Decimal("-7.5"), delta=Decimal("9"))
            )
    with Session(adapter_db) as session, session.begin():
        with pytest.raises(ExpenseSourceError):
            ExpenseInboxAdapter(session, CONFIG).consume(
                outbox_id, lambda _s, _fact: pytest.fail("effect ran")
            )
        assert session.scalar(text("SELECT count(*) FROM projection_probe")) == 0


def test_expense_adapter_t06_caller_rollback_keeps_source_but_removes_projection(
    adapter_db: Engine,
) -> None:
    _, outbox_id, _ = posted(adapter_db)
    with Session(adapter_db) as session:
        session.begin()
        ExpenseInboxAdapter(session, CONFIG).consume(outbox_id, project)
        session.rollback()
    with Session(adapter_db) as session:
        assert session.scalar(select(func.count()).select_from(ExpensePosting)) == 1
        assert session.scalar(select(func.count()).select_from(ConsumerReceipt)) == 0
        assert session.scalar(text("SELECT count(*) FROM projection_probe")) == 0


def test_expense_adapter_t07_platform_source_does_not_get_attributed_to_configured_tenant(
    adapter_db: Engine,
) -> None:
    with Session(adapter_db) as session:
        platform = replace(FACT, attribution=Attribution(None))
        command = replace(statement(ingest(session, platform)), attribution=platform.attribution)
        result = submit(session, command, platform)
        session.commit()
        outbox_id = session.scalar(
            select(ExpenseOutbox.id).where(ExpenseOutbox.posting_id == result.posting_id)
        )
        assert outbox_id is not None
        session.rollback()
        with session.begin(), pytest.raises(ExpenseSourceError):
            ExpenseInboxAdapter(session, CONFIG).consume(outbox_id, project)


def test_expense_adapter_t08_callback_cannot_commit_root(adapter_db: Engine) -> None:
    _, outbox_id, _ = posted(adapter_db)

    def bad(session: Session, source: RetainedExpense) -> str:
        project(session, source)
        session.commit()
        return source.fingerprint()

    with Session(adapter_db) as session, session.begin():
        with pytest.raises(InboxError, match="cannot own"):
            ExpenseInboxAdapter(session, CONFIG).consume(outbox_id, bad)
    with Session(adapter_db) as session:
        assert session.scalar(text("SELECT count(*) FROM projection_probe")) == 0


def test_expense_adapter_t09_credit_keeps_signed_cumulative_economic_semantics(
    adapter_db: Engine,
) -> None:
    _, first_outbox, command = posted(adapter_db)
    with Session(adapter_db) as session, session.begin():
        ExpenseInboxAdapter(session, CONFIG).consume(first_outbox, project)
    with Session(adapter_db) as session:
        credit = replace(
            command,
            source_revision=3,
            expected_sequence=1,
            target_amount=Decimal("-0.125"),
            kind="CREDIT",
        )
        result = submit(session, credit)
        session.commit()
        next_outbox = session.scalar(
            select(ExpenseOutbox.id).where(ExpenseOutbox.posting_id == result.posting_id)
        )
        assert next_outbox is not None
    with Session(adapter_db) as session, session.begin():
        ExpenseInboxAdapter(session, CONFIG).consume(next_outbox, project)
        amounts = session.scalars(text("SELECT amount FROM projection_probe")).all()
        assert sum((Decimal(value) for value in amounts), Decimal(0)) == Decimal("-0.125")
