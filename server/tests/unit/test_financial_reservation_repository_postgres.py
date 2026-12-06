"""Real canonical PostgreSQL financial transitions; synthetic source verifier, no activation."""

import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from threading import Event

import pytest
from sbam_api.financial_reservations.exposure import ExposureError
from sbam_api.financial_reservations.models import FinancialBudget, FinancialReservation
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from test_consumer_inbox_postgres import migrate
from test_expense_ledger import ingest, statement, submit
from test_financial_reservation_repository import (
    dispatch,
    repository,
    seed_budget,
)
from test_financial_reservation_repository import (
    test_financial_sql_t01_admission_event_and_exact_replay as case_once,
)
from test_financial_reservation_repository import (
    test_financial_sql_t02_second_admission_cannot_spend_held_headroom as case_cap,
)
from test_financial_reservation_repository import (
    test_financial_sql_t03_claim_unknown_never_refunds_even_after_cancel_attempt as case_unknown,
)
from test_financial_reservation_repository import (
    test_financial_sql_t04_unclaimed_cancel_releases_once_and_replays as case_cancel,
)
from test_financial_reservation_repository import (
    test_financial_sql_t05_actual_expense_reconciles_once_with_correction_and_credit as case_actual,
)
from test_financial_reservation_repository import (
    test_financial_sql_t06_actual_expense_included_before_new_admission as case_reconcile,
)
from test_financial_reservation_repository import (
    test_financial_sql_t07_platform_expense_and_reservation_remain_explicit as case_platform,
)
from test_financial_reservation_repository import (
    test_financial_sql_t08_caller_rollback_removes_hold_and_event as case_rollback,
)
from test_financial_reservation_repository import (
    test_financial_sql_t09_backlog_refuses_before_partial_application as case_backlog,
)
from test_financial_reservation_repository import (
    test_financial_sql_t10_new_operation_cannot_reserve_same_dispatch_twice as case_dispatch,
)

pytest_plugins = ("test_consumer_inbox_postgres",)


@pytest.fixture
def financial_pg(inbox_db: str) -> Iterator[Engine]:
    migrate(inbox_db, "upgrade", "0094_financial_reservations")
    engine = create_engine(
        inbox_db.replace("postgresql://", "postgresql+psycopg://", 1),
        poolclass=NullPool,
        hide_parameters=True,
    )
    try:
        seed_budget(engine)
        yield engine
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "case",
    [
        case_once,
        case_cap,
        case_unknown,
        case_cancel,
        case_actual,
        case_reconcile,
        case_platform,
        case_rollback,
        case_backlog,
        case_dispatch,
    ],
    ids=[
        "replay",
        "cap",
        "unknown",
        "cancel",
        "actual",
        "reconcile",
        "platform",
        "rollback",
        "backlog",
        "dispatch",
    ],
)
def test_financial_repository_pg01_same_sql_cases_with_real_guards(
    financial_pg: Engine,
    case: Callable[[Engine], None],
) -> None:
    case(financial_pg)


def test_financial_repository_pg02_racing_admissions_block_and_cannot_overreserve(
    financial_pg: Engine,
) -> None:
    first_attempt, second_attempt = dispatch(financial_pg), dispatch(financial_pg)
    started = Event()
    pid: list[int] = []

    def follower() -> str:
        with Session(financial_pg) as session, session.begin():
            session.execute(text("SET LOCAL statement_timeout='5s'"))
            pid.append(session.scalar(text("SELECT pg_backend_pid()")))
            started.set()
            repo = repository(session)
            try:
                repo.reserve(
                    uuid.uuid4(),
                    second_attempt,
                    Decimal(60),
                    operation_id=uuid.uuid4(),
                    expected_revision=2,
                )
            except ExposureError as error:
                assert "cap" in str(error)
                return "DENIED"
            return "APPLIED"

    with Session(financial_pg) as first, ThreadPoolExecutor(max_workers=1) as workers:
        first.begin()
        repository(first).reserve(
            uuid.uuid4(), first_attempt, Decimal(60), operation_id=uuid.uuid4(), expected_revision=1
        )
        future = workers.submit(follower)
        try:
            assert started.wait(3)
            deadline = time.monotonic() + 3
            blocked = False
            with financial_pg.connect() as observer:
                while time.monotonic() < deadline:
                    blocked = bool(
                        observer.scalar(
                            text("SELECT cardinality(pg_blocking_pids(:pid))>0"), {"pid": pid[0]}
                        )
                    )
                    if blocked:
                        break
                    time.sleep(0.01)
            assert blocked
            first.commit()
            assert future.result(timeout=4) == "DENIED"
        finally:
            first.rollback()
    with financial_pg.connect() as connection:
        assert connection.scalar(select(FinancialBudget.held)) == 60


def test_financial_repository_pg03_missing_transition_evidence_cannot_commit(
    financial_pg: Engine,
) -> None:
    from sqlalchemy.exc import DBAPIError

    attempt, hold = dispatch(financial_pg), uuid.uuid4()
    with Session(financial_pg) as session, session.begin():
        repository(session).reserve(
            hold, attempt, Decimal(5), operation_id=uuid.uuid4(), expected_revision=1
        )
    with (
        pytest.raises(DBAPIError, match="retained latest event"),
        financial_pg.begin() as connection,
    ):
        connection.execute(
            text(
                "UPDATE sbam.financial_reservations SET state='CLAIMED',"
                "claim_id=:claim,revision=2 WHERE id=:id"
            ),
            {"claim": uuid.uuid4(), "id": hold},
        )
    with financial_pg.connect() as connection:
        assert connection.scalar(select(FinancialReservation.state)) == "HELD"


def wait_blocked(engine: Engine, started: Event, pid: list[int]) -> None:
    assert started.wait(3)
    deadline = time.monotonic() + 3
    with engine.connect() as connection:
        while time.monotonic() < deadline:
            if connection.scalar(
                text("SELECT cardinality(pg_blocking_pids(:pid))>0"), {"pid": pid[0]}
            ):
                return
            time.sleep(0.01)
    pytest.fail("required financial writer barrier not observed")


def test_financial_repository_pg04_admission_waits_for_expense_then_counts_new_liability(
    financial_pg: Engine,
) -> None:
    attempt = dispatch(financial_pg)
    with Session(financial_pg) as session:
        command = replace(statement(ingest(session)), target_amount=Decimal(20))
    started = Event()
    pid: list[int] = []

    def follower() -> str:
        with Session(financial_pg) as session, session.begin():
            session.execute(text("SET LOCAL statement_timeout='5s'"))
            pid.append(session.scalar(text("SELECT pg_backend_pid()")))
            started.set()
            try:
                repository(session).reserve(
                    uuid.uuid4(),
                    attempt,
                    Decimal(81),
                    operation_id=uuid.uuid4(),
                    expected_revision=1,
                )
            except ExposureError as error:
                assert "cap" in str(error)
                return "DENIED"
            return "APPLIED"

    with Session(financial_pg) as expense, ThreadPoolExecutor(max_workers=1) as workers:
        submit(expense, command)  # existing actual ledger holds account SHARE until commit
        future = workers.submit(follower)
        try:
            wait_blocked(financial_pg, started, pid)
            expense.commit()
            assert future.result(timeout=4) == "DENIED"
        finally:
            expense.rollback()
    with financial_pg.connect() as connection:
        assert connection.scalar(select(FinancialBudget.net_expense)) == 20
        assert connection.scalar(select(FinancialBudget.held)) == 0


def test_financial_repository_pg05_claim_winner_prevents_later_cancel_refund(
    financial_pg: Engine,
) -> None:
    attempt, hold = dispatch(financial_pg), uuid.uuid4()
    with Session(financial_pg) as session, session.begin():
        repository(session).reserve(
            hold, attempt, Decimal(7), operation_id=uuid.uuid4(), expected_revision=1
        )
    started = Event()
    pid: list[int] = []

    def follower() -> str:
        with Session(financial_pg) as session, session.begin():
            session.execute(text("SET LOCAL statement_timeout='5s'"))
            pid.append(session.scalar(text("SELECT pg_backend_pid()")))
            started.set()
            try:
                repository(session).transition(
                    hold,
                    operation_id=uuid.uuid4(),
                    expected_revision=2,
                    expected_budget_revision=3,
                    kind="CANCEL",
                )
            except ExposureError as error:
                assert "cannot refund" in str(error)
                return "DENIED"
            return "REFUNDED"

    with Session(financial_pg) as winner, ThreadPoolExecutor(max_workers=1) as workers:
        winner.begin()
        repository(winner).transition(
            hold,
            operation_id=uuid.uuid4(),
            expected_revision=1,
            expected_budget_revision=2,
            kind="CLAIM",
            claim_id=uuid.uuid4(),
        )
        future = workers.submit(follower)
        try:
            wait_blocked(financial_pg, started, pid)
            winner.commit()
            assert future.result(timeout=4) == "DENIED"
        finally:
            winner.rollback()
    with financial_pg.connect() as connection:
        assert connection.scalar(select(FinancialBudget.held)) == 7
        assert connection.scalar(select(FinancialReservation.state)) == "CLAIMED"


def test_financial_repository_pg06_business_savepoint_rollback_keeps_financial_guard_root(
    financial_pg: Engine,
) -> None:
    attempt = dispatch(financial_pg)
    with Session(financial_pg) as session, session.begin():
        repo = repository(session)  # acquire R1 before the business savepoint
        with pytest.raises(ValueError, match="late denial"), session.begin_nested():
            repo.reserve(
                uuid.uuid4(), attempt, Decimal(7), operation_id=uuid.uuid4(), expected_revision=1
            )
            raise ValueError("late denial")
        assert session.scalar(select(FinancialBudget.held)) == 0
        assert session.scalar(select(FinancialReservation.id)) is None
    with financial_pg.connect() as connection:
        assert connection.scalar(select(FinancialBudget.held)) == 0
