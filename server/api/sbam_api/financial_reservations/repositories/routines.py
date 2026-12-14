"""Raw SQL for `bam_finance.reserve_v1` / `transition_v1` / `settle_v1`, and the two narrow,
column-scoped reads a caller needs before calling them (current budget revision, current
reservation state). Plain, synchronous functions: the caller (an async executor) wraps them in
`asyncio.to_thread`, same convention as `workers/sbam_workers/llm/store.py`.

Each function is one short, independent transaction: opens its own session, commits or rolls back,
and returns. No refusal translation here (that is ERRCODE 28000, "finance authority unavailable",
and is this module's caller's concern, not this one's) — a failed call rolls back and re-raises
whatever SQLAlchemy raised, unchanged.
"""

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

# Function names are fixed literals (not interpolated — no S608 injection surface); matched
# against reserve_security_sql.RESERVE_SIGNATURE/TRANSITION_SIGNATURE and
# settle_security_sql.SETTLE_SIGNATURE by test_finance_routines_repository.py.
_RESERVE = text(
    "SELECT * FROM bam_finance.reserve_v1(:account_id,:currency,:reservation_id,:dispatch_id,"
    ":amount,:operation_id,:expected_revision)"
)
_TRANSITION = text(
    "SELECT * FROM bam_finance.transition_v1(:account_id,:currency,:reservation_id,:operation_id,"
    ":expected_reservation_revision,:expected_budget_revision,:kind,:claim_id)"
)
_SETTLE = text(
    "SELECT * FROM bam_finance.settle_v1(:account_id,:currency,:reservation_id,:operation_id,"
    ":claim_id,:result_sha256)"
)

# Read-only, column-scoped (mirrors the routines' own column-scoped UPDATE grants — see
# reserve_security_sql.reserve_ddl — not a blanket table grant): draft DDL in
# docs/security/finance-grant-draft.sql, not applied anywhere.
_BUDGET_REVISION = text(
    "SELECT revision FROM sbam.financial_budgets WHERE financial_account_id=:account_id "
    "AND currency=:currency"
)
_RESERVATION_STATE = text(
    "SELECT state, revision, claim_id FROM sbam.financial_reservations WHERE id=:reservation_id"
)


@dataclass(frozen=True, slots=True)
class RoutineRow:
    outcome: Literal["applied", "replay"]
    reservation_id: uuid.UUID
    reservation_revision: int
    budget_revision: int


@dataclass(frozen=True, slots=True)
class ReservationRow:
    state: str
    revision: int
    claim_id: uuid.UUID | None


def budget_revision(sessions: sessionmaker[Session], account_id: uuid.UUID, currency: str) -> int:
    with sessions() as session:
        revision: int = session.execute(
            _BUDGET_REVISION, {"account_id": account_id, "currency": currency}
        ).scalar_one()
        session.commit()
        return revision


def reservation_state(
    sessions: sessionmaker[Session], reservation_id: uuid.UUID
) -> ReservationRow | None:
    with sessions() as session:
        row = (
            session.execute(_RESERVATION_STATE, {"reservation_id": reservation_id})
            .mappings()
            .one_or_none()
        )
        session.commit()
        if row is None:
            return None
        return ReservationRow(row["state"], row["revision"], row["claim_id"])


def _run(sessions: sessionmaker[Session], statement, params: dict[str, object]) -> RoutineRow:  # type: ignore[no-untyped-def]
    with sessions() as session:
        try:
            row = session.execute(statement, params).mappings().one()
            session.commit()
        except DBAPIError:
            session.rollback()
            raise
    return RoutineRow(
        row["outcome"], row["reservation_id"], row["reservation_revision"], row["budget_revision"]
    )


def reserve(
    sessions: sessionmaker[Session],
    *,
    account_id: uuid.UUID,
    currency: str,
    reservation_id: uuid.UUID,
    dispatch_id: uuid.UUID,
    amount: Decimal,
    operation_id: uuid.UUID,
    expected_revision: int,
) -> RoutineRow:
    return _run(
        sessions,
        _RESERVE,
        {
            "account_id": account_id,
            "currency": currency,
            "reservation_id": reservation_id,
            "dispatch_id": dispatch_id,
            "amount": amount,
            "operation_id": operation_id,
            "expected_revision": expected_revision,
        },
    )


def transition(
    sessions: sessionmaker[Session],
    *,
    account_id: uuid.UUID,
    currency: str,
    reservation_id: uuid.UUID,
    operation_id: uuid.UUID,
    expected_reservation_revision: int,
    expected_budget_revision: int,
    kind: Literal["CLAIM", "UNCERTAIN", "CANCEL"],
    claim_id: uuid.UUID | None,
) -> RoutineRow:
    return _run(
        sessions,
        _TRANSITION,
        {
            "account_id": account_id,
            "currency": currency,
            "reservation_id": reservation_id,
            "operation_id": operation_id,
            "expected_reservation_revision": expected_reservation_revision,
            "expected_budget_revision": expected_budget_revision,
            "kind": kind,
            "claim_id": claim_id,
        },
    )


def settle(
    sessions: sessionmaker[Session],
    *,
    account_id: uuid.UUID,
    currency: str,
    reservation_id: uuid.UUID,
    operation_id: uuid.UUID,
    claim_id: uuid.UUID,
    result_sha256: str,
) -> RoutineRow:
    return _run(
        sessions,
        _SETTLE,
        {
            "account_id": account_id,
            "currency": currency,
            "reservation_id": reservation_id,
            "operation_id": operation_id,
            "claim_id": claim_id,
            "result_sha256": result_sha256,
        },
    )
