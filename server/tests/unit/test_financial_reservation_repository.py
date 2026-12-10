"""Real SQL repository arithmetic/replay with synthetic finance sources; SQLite only."""

import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sbam_api.accounting.repository import DispatchAuthorization, PriceCatalog
from sbam_api.db.base import Base
from sbam_api.db.session import make_engine
from sbam_api.financial_reservations.exposure import ExposureError
from sbam_api.financial_reservations.models import (
    FinancialBudget,
    FinancialBudgetEvent,
    FinancialReservation,
)
from sbam_api.financial_reservations.repository import FinancialExposureRepository
from sbam_api.metering.identity import Attribution
from sbam_api.metering.pricing import DispatchPriceBinding
from sqlalchemy import Engine, event, func, select
from sqlalchemy.orm import Session
from test_expense_ledger import ACCOUNT, FACT, ingest, prepare, statement, submit
from test_metering_ingestion import A
from test_metering_pricing import PRICE, WHEN
from test_scope_lineage import _tables

BUDGET = uuid.UUID(int=801)
HASH = "sha256:" + "b" * 64
NOW = datetime(2026, 12, 5, tzinfo=UTC)


def seed_budget(db: Engine) -> None:
    prepare(db)
    with Session(db) as session:
        PriceCatalog(session).publish(PRICE)
        session.commit()
        session.add(
            FinancialBudget(
                id=BUDGET,
                financial_account_id=ACCOUNT,
                currency="USD",
                cap=Decimal(100),
                net_expense=Decimal(0),
                held=Decimal(0),
                policy_sha256=HASH,
                revision=1,
            )
        )
        session.commit()


@pytest.fixture
def financial_db(tmp_path: Path) -> Iterator[Engine]:
    engine = make_engine("sqlite:///" + str(tmp_path / "exposure.db")).execution_options(
        schema_translate_map={"sbam": None}
    )

    @event.listens_for(engine, "connect")
    def setup(connection: object, _record: object) -> None:
        connection.execute("PRAGMA foreign_keys=ON")  # type: ignore[attr-defined]
        connection.isolation_level = None  # type: ignore[attr-defined]

    @event.listens_for(engine, "begin")
    def begin(connection: object) -> None:
        connection.exec_driver_sql("BEGIN")  # type: ignore[attr-defined]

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
        "usage_price_versions",
        "dispatch_price_bindings",
        "financial_budgets",
        "financial_reservations",
        "financial_terminal_resolutions",
        "financial_budget_events",
    )
    _tables()  # Resolve the new receipt FK graph; create only this fixture's explicit tables.
    Base.metadata.create_all(engine, tables=[Base.metadata.tables["sbam." + n] for n in names])
    seed_budget(engine)
    yield engine
    engine.dispose()


def dispatch(db: Engine, *, platform: bool = False) -> uuid.UUID:
    attempt = uuid.uuid4()
    scope = Attribution(None) if platform else Attribution(A, attempt_id=attempt)
    binding = DispatchPriceBinding(PRICE.id, PRICE.fingerprint(), ACCOUNT, PRICE.model, WHEN)
    with Session(db) as session:
        PriceCatalog(session).capture_dispatch(
            attempt, binding, lambda _: DispatchAuthorization(binding, scope)
        )
        session.commit()
    return attempt


def repository(session: Session) -> FinancialExposureRepository:
    result = FinancialExposureRepository(session, clock=lambda: NOW)
    result.acquire(ACCOUNT, "USD")
    return result


def test_financial_sql_t01_admission_event_and_exact_replay(financial_db: Engine) -> None:
    attempt, hold, operation = dispatch(financial_db), uuid.uuid4(), uuid.uuid4()
    with Session(financial_db) as session, session.begin():
        result = repository(session).reserve(
            hold, attempt, Decimal(70), operation_id=operation, expected_revision=1
        )
        assert result.outcome == "APPLIED" and result.revision == 2
    with Session(financial_db) as session, session.begin():
        replay = repository(session).reserve(
            hold, attempt, Decimal(70), operation_id=operation, expected_revision=1
        )
        assert replay.outcome == "REPLAY" and replay.event_id == result.event_id
        assert session.scalar(select(FinancialBudget.held)) == Decimal(70)
        assert session.scalar(select(func.count()).select_from(FinancialBudgetEvent)) == 1


def test_financial_sql_t02_second_admission_cannot_spend_held_headroom(
    financial_db: Engine,
) -> None:
    first, second = dispatch(financial_db), dispatch(financial_db)
    with Session(financial_db) as session, session.begin():
        repository(session).reserve(
            uuid.uuid4(), first, Decimal(70), operation_id=uuid.uuid4(), expected_revision=1
        )
    with (
        pytest.raises(ExposureError, match="cap"),
        Session(financial_db) as session,
        session.begin(),
    ):
        repository(session).reserve(
            uuid.uuid4(), second, Decimal(31), operation_id=uuid.uuid4(), expected_revision=2
        )
    with Session(financial_db) as session:
        assert session.scalar(select(FinancialBudget.held)) == 70
        assert session.scalar(select(func.count()).select_from(FinancialReservation)) == 1


def test_financial_sql_t03_claim_unknown_never_refunds_even_after_cancel_attempt(
    financial_db: Engine,
) -> None:
    attempt, hold = dispatch(financial_db), uuid.uuid4()
    with Session(financial_db) as session, session.begin():
        repository(session).reserve(
            hold, attempt, Decimal(7), operation_id=uuid.uuid4(), expected_revision=1
        )
    claim = uuid.uuid4()
    for kind, hold_rev, budget_rev in [("CLAIM", 1, 2), ("UNCERTAIN", 2, 3)]:
        with Session(financial_db) as session, session.begin():
            repository(session).transition(
                hold,
                operation_id=uuid.uuid4(),
                expected_revision=hold_rev,
                expected_budget_revision=budget_rev,
                kind=kind,
                claim_id=claim,
            )
    with (
        pytest.raises(ExposureError, match="cannot refund"),
        Session(financial_db) as session,
        session.begin(),
    ):
        repository(session).transition(
            hold,
            operation_id=uuid.uuid4(),
            expected_revision=3,
            expected_budget_revision=4,
            kind="CANCEL",
        )
    with Session(financial_db) as session:
        assert session.scalar(select(FinancialBudget.held)) == 7
        assert session.scalar(select(FinancialReservation.state)) == "UNCERTAIN"


def test_financial_sql_t04_unclaimed_cancel_releases_once_and_replays(financial_db: Engine) -> None:
    attempt, hold = dispatch(financial_db), uuid.uuid4()
    with Session(financial_db) as session, session.begin():
        repository(session).reserve(
            hold, attempt, Decimal(7), operation_id=uuid.uuid4(), expected_revision=1
        )
    operation = uuid.uuid4()
    for expected in ["APPLIED", "REPLAY"]:
        with Session(financial_db) as session, session.begin():
            result = repository(session).transition(
                hold,
                operation_id=operation,
                expected_revision=1,
                expected_budget_revision=2,
                kind="CANCEL",
            )
            assert result.outcome == expected
    with Session(financial_db) as session:
        assert session.scalar(select(FinancialBudget.held)) == 0
        assert session.scalar(select(func.count()).select_from(FinancialBudgetEvent)) == 2


def test_financial_sql_t05_actual_expense_reconciles_once_with_correction_and_credit(
    financial_db: Engine,
) -> None:
    with Session(financial_db) as session:
        command = statement(ingest(session))
        submit(session, command)
        session.commit()
        submit(
            session,
            replace(
                command,
                source_revision=2,
                expected_sequence=1,
                target_amount=Decimal("-0.125"),
                kind="CREDIT",
            ),
        )
        session.commit()
    with Session(financial_db) as session, session.begin():
        repo = repository(session)
        assert repo.reconcile() == 2
        assert repo.reconcile() == 0
    with Session(financial_db) as session:
        assert session.scalar(select(FinancialBudget.net_expense)) == Decimal("-0.125")
        assert session.scalar(select(FinancialBudget.held)) == 0


def test_financial_sql_t06_actual_expense_included_before_new_admission(
    financial_db: Engine,
) -> None:
    with Session(financial_db) as session:
        command = replace(statement(ingest(session)), target_amount=Decimal(20))
        submit(session, command)
        session.commit()
    attempt = dispatch(financial_db)
    with (
        pytest.raises(ExposureError, match="cap"),
        Session(financial_db) as session,
        session.begin(),
    ):
        repository(session).reserve(
            uuid.uuid4(), attempt, Decimal(81), operation_id=uuid.uuid4(), expected_revision=1
        )
    with Session(financial_db) as session, session.begin():
        repository(session).reserve(
            uuid.uuid4(), attempt, Decimal(80), operation_id=uuid.uuid4(), expected_revision=1
        )
        assert session.scalar(select(FinancialBudget.net_expense)) == 20
        assert session.scalar(select(FinancialBudget.held)) == 80


def test_financial_sql_t07_platform_expense_and_reservation_remain_explicit(
    financial_db: Engine,
) -> None:
    attempt = dispatch(financial_db, platform=True)
    with Session(financial_db) as session:
        fact = replace(FACT, attribution=Attribution(None))
        command = replace(statement(ingest(session, fact)), attribution=fact.attribution)
        submit(session, command, fact)
        session.commit()
    with Session(financial_db) as session, session.begin():
        repository(session).reserve(
            uuid.uuid4(), attempt, Decimal(2), operation_id=uuid.uuid4(), expected_revision=1
        )
        row = session.scalar(select(FinancialReservation))
        assert row is not None and row.tenant_id is None
        assert session.scalar(select(FinancialBudget.net_expense)) == Decimal("1.5")


def test_financial_sql_t08_caller_rollback_removes_hold_and_event(financial_db: Engine) -> None:
    attempt = dispatch(financial_db)
    with Session(financial_db) as session:
        session.begin()
        repository(session).reserve(
            uuid.uuid4(), attempt, Decimal(7), operation_id=uuid.uuid4(), expected_revision=1
        )
        session.rollback()
    with Session(financial_db) as session:
        assert session.scalar(select(FinancialBudget.held)) == 0
        assert session.scalar(select(func.count()).select_from(FinancialBudgetEvent)) == 0


def test_financial_sql_t09_backlog_refuses_before_partial_application(
    financial_db: Engine,
) -> None:
    with Session(financial_db) as session:
        command = statement(ingest(session))
        submit(session, command)
        session.commit()
        submit(
            session,
            replace(
                command,
                source_revision=2,
                expected_sequence=1,
                target_amount=Decimal(2),
                kind="CORRECTION",
            ),
        )
        session.commit()
    with Session(financial_db) as session, session.begin():
        with pytest.raises(ExposureError, match="backlog"):
            repository(session).reconcile(limit=1)
        assert session.scalar(select(FinancialBudget.net_expense)) == 0
        assert session.scalar(select(func.count()).select_from(FinancialBudgetEvent)) == 0


def test_financial_sql_t10_new_operation_cannot_reserve_same_dispatch_twice(
    financial_db: Engine,
) -> None:
    attempt = dispatch(financial_db)
    with Session(financial_db) as session, session.begin():
        repository(session).reserve(
            uuid.uuid4(), attempt, Decimal(7), operation_id=uuid.uuid4(), expected_revision=1
        )
    with (
        pytest.raises(ExposureError, match="already reserved"),
        Session(financial_db) as session,
        session.begin(),
    ):
        repository(session).reserve(
            uuid.uuid4(), attempt, Decimal(8), operation_id=uuid.uuid4(), expected_revision=2
        )


@pytest.mark.parametrize("revision", [True, 0, -1, 2**63])
def test_financial_sql_t11_admission_revision_is_typed_not_boolean(
    financial_db: Engine, revision: int
) -> None:
    attempt = dispatch(financial_db)
    with Session(financial_db) as session, session.begin():
        with pytest.raises(ExposureError, match="revision"):
            repository(session).reserve(
                uuid.uuid4(),
                attempt,
                Decimal(1),
                operation_id=uuid.uuid4(),
                expected_revision=revision,
            )
        assert session.scalar(select(func.count()).select_from(FinancialReservation)) == 0
