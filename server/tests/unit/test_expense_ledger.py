"""Verified economic identity, corrections and committed quarantine. PG tests are separate."""

import uuid
from collections.abc import Iterator
from dataclasses import replace
from decimal import Decimal, Inexact, localcontext
from pathlib import Path

import pytest
from sbam_api.accounting.expenses import (
    ExpenseStatement,
    ExpenseVerification,
    money_decimal,
    money_units,
)
from sbam_api.accounting.ledger.models import (
    ExpenseConflict,
    ExpenseEvent,
    ExpenseOutbox,
    ExpensePosting,
    ExpenseReceipt,
    ProducerFinancialBinding,
)
from sbam_api.accounting.ledger.repository import ExpenseError, ExpenseRepository, ExpenseResult
from sbam_api.accounting.models import FinancialAccount
from sbam_api.db.base import Base
from sbam_api.db.session import make_engine
from sbam_api.identity.models import Tenant
from sbam_api.metering.identity import Observation
from sbam_api.metering.models import MeteringProducer
from sbam_api.metering.repository import ObservationRepository
from sqlalchemy import Engine, event, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from test_metering_ingestion import FACT as RAW
from test_metering_ingestion import OTHER, PRODUCER, A, B

ACCOUNT = uuid.UUID(int=1)
FACT = replace(RAW, evidence_sha256="sha256:" + "a" * 64)


def prepare(engine: Engine) -> None:
    with Session(engine) as s:
        s.add_all([Tenant(id=t, name=str(t), status="ACTIVE", row_version=1) for t in (A, B)])
        s.add(
            FinancialAccount(
                id=ACCOUNT,
                provider="synthetic",
                external_account_ref="account-1",
                verification_sha256="sha256:" + "b" * 64,
            )
        )
        s.add_all(
            [
                MeteringProducer(
                    id=p,
                    source_system="synthetic",
                    account_ref=str(p),
                    stream_name="responses",
                    enabled=True,
                )
                for p in (PRODUCER, OTHER)
            ]
        )
        s.flush()
        s.add_all(
            [
                ProducerFinancialBinding(
                    producer_id=p,
                    financial_account_id=ACCOUNT,
                    verification_sha256="sha256:" + "c" * 64,
                )
                for p in (PRODUCER, OTHER)
            ]
        )
        s.commit()


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Engine]:
    engine = make_engine(
        "sqlite:///" + str(tmp_path / "expenses.db"), poolclass=NullPool
    ).execution_options(schema_translate_map={"sbam": None})

    @event.listens_for(engine, "connect")
    def foreign_keys(connection: object, _record: object) -> None:
        connection.execute("PRAGMA foreign_keys=ON")  # type: ignore[attr-defined]

    names = (
        "tenants",
        "metering_producers",
        "usage_observations",
        "usage_conflicts",
        "metering_outbox",
        "financial_accounts",
        "producer_financial_bindings",
        "expense_events",
        "expense_postings",
        "expense_conflicts",
        "expense_outbox",
        "expense_receipts",
    )
    Base.metadata.create_all(engine, tables=[Base.metadata.tables["sbam." + n] for n in names])
    prepare(engine)
    yield engine
    engine.dispose()


def ingest(s: Session, fact: Observation = FACT) -> uuid.UUID:
    result = ObservationRepository(s, fact.key.producer_id, lambda _: fact.attribution).ingest(fact)
    s.commit()
    assert result.observation_id is not None
    return result.observation_id


def statement(observation_id: uuid.UUID, fact: Observation = FACT) -> ExpenseStatement:
    return ExpenseStatement(
        ACCOUNT,
        "provider-account-lifetime",
        "economic-request-7",
        0,
        observation_id,
        fact.attribution,
        "USD",
        Decimal("1.5"),
        "REPORT",
        "sha256:" + "d" * 64,
        0,
    )


def submit(s: Session, command: ExpenseStatement, fact: Observation = FACT) -> ExpenseResult:
    return ExpenseRepository(
        s,
        lambda _: ExpenseVerification(
            command.fingerprint(), fact.fingerprint(), "synthetic-verifier/v1"
        ),
    ).submit(command)


def test_expense_t01_identical_report_replay_and_private_outbox(db: Engine) -> None:
    with Session(db) as s:
        cmd = statement(ingest(s))
        first = submit(s, cmd)
        s.commit()
        replay = submit(s, replace(cmd, expected_sequence=99))
        s.commit()
        assert (first.outcome, replay.outcome) == ("POSTED", "REPLAY")
        assert first.posting_id == replay.posting_id
        assert s.scalar(select(func.count()).select_from(ExpensePosting)) == 1
        assert s.scalar(select(func.count()).select_from(ExpenseOutbox)) == 1
        assert s.scalar(select(ExpenseEvent.net_amount)) == Decimal("1.5")


def test_expense_t02_another_producer_or_transport_is_not_another_expense(db: Engine) -> None:
    with Session(db) as s:
        cmd = statement(ingest(s))
        original = submit(s, cmd)
        s.commit()
        wrapper = replace(FACT, key=replace(FACT.key, producer_id=OTHER))
        repeated = replace(cmd, observation_id=ingest(s, wrapper), expected_sequence=100)
        assert repeated.fingerprint() == cmd.fingerprint()
        replay = submit(s, repeated, wrapper)
        s.commit()
        assert replay.posting_id == original.posting_id
        assert s.scalar(select(func.count()).select_from(ExpensePosting)) == 1
        assert s.scalar(select(func.count()).select_from(ExpenseReceipt)) == 2


def test_expense_t03_correction_appends_delta_and_old_report_never_rewinds(db: Engine) -> None:
    with Session(db) as s:
        cmd = statement(ingest(s))
        submit(s, cmd)
        s.commit()
        correction = replace(
            cmd,
            source_revision=2,
            expected_sequence=1,
            target_amount=Decimal("1.2"),
            kind="CORRECTION",
            economic_evidence_sha256="sha256:" + "e" * 64,
        )
        result = submit(s, correction)
        s.commit()
        assert result.sequence == 2
        old = submit(s, cmd)
        s.commit()
        assert old.outcome == "REPLAY" and old.sequence == 1
        assert s.scalar(select(ExpenseEvent.net_amount)) == Decimal("1.2")
        deltas = s.scalars(select(ExpensePosting.delta).order_by(ExpensePosting.sequence)).all()
        assert deltas == [Decimal("1.5"), Decimal("-0.3")]


def test_expense_t04_stale_sequence_commits_refusal_then_fresh_retry_posts(db: Engine) -> None:
    with Session(db) as s:
        cmd = statement(ingest(s))
        submit(s, cmd)
        s.commit()
        next_report = replace(cmd, source_revision=1, target_amount=Decimal("1.7"))
        refused = submit(s, next_report)
        s.commit()
        assert refused.outcome == "QUARANTINED"
        assert s.scalar(select(ExpenseConflict.reason)) == "STALE_SEQUENCE"
        assert s.scalar(select(ExpenseConflict.payload)) == next_report.canonical_payload()
        s.commit()
        posted = submit(s, replace(next_report, expected_sequence=1))
        s.commit()
        assert posted.outcome == "POSTED"
        assert s.scalar(select(func.count()).select_from(ExpenseOutbox)) == 3


@pytest.mark.parametrize("reason", ["STALE_REVISION", "STATEMENT_CONFLICT", "CURRENCY_MISMATCH"])
def test_expense_t05_conflicts_do_not_change_projection(db: Engine, reason: str) -> None:
    with Session(db) as s:
        cmd = replace(statement(ingest(s)), source_revision=10)
        submit(s, cmd)
        s.commit()
        changed = (
            replace(cmd, source_revision=9, expected_sequence=1)
            if reason == "STALE_REVISION"
            else (
                replace(cmd, target_amount=Decimal("1.6"))
                if reason == "STATEMENT_CONFLICT"
                else replace(cmd, currency="EUR")
            )
        )
        result = submit(s, changed)
        s.commit()
        assert result.outcome == "QUARANTINED"
        assert s.scalar(select(ExpenseConflict.reason)) == reason
        assert s.scalar(select(ExpenseEvent.net_amount)) == Decimal("1.5")


def test_expense_t06_same_economic_key_under_another_tenant_quarantines(db: Engine) -> None:
    with Session(db) as s:
        cmd = statement(ingest(s))
        submit(s, cmd)
        s.commit()
        foreign = replace(
            FACT,
            key=replace(FACT.key, external_event_key="other-tenant-observation"),
            attribution=replace(FACT.attribution, tenant_id=B),
        )
        foreign_cmd = replace(
            cmd, observation_id=ingest(s, foreign), attribution=foreign.attribution
        )
        submit(s, foreign_cmd, foreign)
        s.commit()
        assert s.scalar(select(ExpenseConflict.reason)) == "ATTRIBUTION_MISMATCH"
        assert s.scalar(select(func.count()).select_from(ExpenseEvent)) == 1


def test_expense_t07_missing_or_mismatched_verification_cannot_post(db: Engine) -> None:
    with Session(db) as s:
        cmd = statement(ingest(s))
        for proof in (None, ExpenseVerification("sha256:" + "f" * 64, FACT.fingerprint(), "wrong")):
            with pytest.raises(ExpenseError, match="missing or mismatched"):
                ExpenseRepository(s, lambda _, proof=proof: proof).submit(cmd)  # type: ignore[misc]
        with pytest.raises(ExpenseError, match="raw evidence"):
            ExpenseRepository(
                s, lambda _: ExpenseVerification(cmd.fingerprint(), "sha256:" + "f" * 64, "wrong")
            ).submit(cmd)
        s.rollback()
        assert s.scalar(select(func.count()).select_from(ExpenseEvent)) == 0


def test_expense_t08_unregistered_producer_mapping_cannot_post(db: Engine) -> None:
    with Session(db) as s:
        cmd = statement(ingest(s))
        binding = s.get(ProducerFinancialBinding, PRODUCER)
        s.delete(binding)
        s.commit()
        with pytest.raises(ExpenseError, match="mapping"):
            submit(s, cmd)


def test_expense_t09_prelocked_or_verifier_mutated_session_refuses(db: Engine) -> None:
    with Session(db) as s:
        cmd = statement(ingest(s))
        s.scalar(select(FinancialAccount.id))
        with pytest.raises(ExpenseError, match="fresh"):
            submit(s, cmd)
        s.rollback()

        def verifier(command: ExpenseStatement) -> ExpenseVerification:
            s.scalar(select(FinancialAccount.id))
            return ExpenseVerification(command.fingerprint(), FACT.fingerprint(), "bad-verifier")

        with pytest.raises(ExpenseError, match="must not use"):
            ExpenseRepository(s, verifier).submit(cmd)


def test_expense_t10_explicit_credit_and_rollback_leave_no_phantom_cost(db: Engine) -> None:
    with Session(db) as s:
        cmd = replace(statement(ingest(s)), target_amount=Decimal("-0.4"), kind="CREDIT")
        submit(s, cmd)
        s.rollback()
        assert s.scalar(select(func.count()).select_from(ExpenseEvent)) == 0
        s.commit()
        result = submit(s, cmd)
        s.commit()
        assert result.outcome == "POSTED"
        assert s.scalar(select(ExpensePosting.delta)) == Decimal("-0.4")


@pytest.mark.parametrize(
    "value", [Decimal("NaN"), Decimal("Infinity"), Decimal("1e-13"), Decimal("1e16"), 0.1]
)
def test_expense_t11_money_refuses_inexact_or_invalid_values(value: Decimal) -> None:
    with pytest.raises(ValueError):
        money_units(value)


def test_expense_t12_signed_money_is_context_independent() -> None:
    value = Decimal("-9999999999999999.999999999999")
    with localcontext() as ctx:
        ctx.prec = 1
        ctx.traps[Inexact] = True
        units = money_units(value)
        assert money_decimal(units) == value
        assert money_decimal(-units - units) == Decimal("19999999999999999.999999999998")
    with pytest.raises(ValueError, match="CREDIT"):
        replace(statement(uuid.uuid4()), target_amount=Decimal(-1))
