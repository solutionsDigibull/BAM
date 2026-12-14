"""Raw SQL for `bam_finance.reserve_v1` / `transition_v1` / `settle_v1` / `state_v1`. Plain,
synchronous functions: the caller (an async executor) wraps them in `asyncio.to_thread`, same
convention as `workers/sbam_workers/llm/store.py`.

`state_v1` (`docs/security/finance-execution-login-red-packet.md`) is the dedicated read routine a
caller needs before calling the three write routines (current budget revision, current reservation
state/revision/claim_id) — not a column-scoped grant: every caller-facing surface in `bam_finance`
is a routine, reviewer direction 2026-12-15.

Each function is one short, independent transaction: opens its own session, commits or rolls back,
and returns. No refusal translation here (that is ERRCODE 28000, "finance authority unavailable",
and is this module's caller's concern, not this one's) — a failed call rolls back and re-raises
whatever SQLAlchemy raised, unchanged.
"""

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from sqlalchemy import TextClause, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

# Function names are fixed literals (not interpolated — no S608 injection surface); matched
# against reserve_security_sql.RESERVE_SIGNATURE/TRANSITION_SIGNATURE,
# settle_security_sql.SETTLE_SIGNATURE and state_security_sql.STATE_SIGNATURE by
# test_finance_routines_repository.py.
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
_STATE = text("SELECT * FROM bam_finance.state_v1(:account_id,:currency,:reservation_id)")


@dataclass(frozen=True, slots=True)
class RoutineRow:
    outcome: Literal["applied", "replay"]
    reservation_id: uuid.UUID
    reservation_revision: int
    budget_revision: int


@dataclass(frozen=True, slots=True)
class StateRow:
    budget_revision: int
    reservation_state: str | None
    reservation_revision: int | None
    claim_id: uuid.UUID | None


def state(
    sessions: sessionmaker[Session], account_id: uuid.UUID, currency: str, reservation_id: uuid.UUID
) -> StateRow:
    with sessions() as session:
        try:
            row = (
                session.execute(
                    _STATE,
                    {
                        "account_id": account_id,
                        "currency": currency,
                        "reservation_id": reservation_id,
                    },
                )
                .mappings()
                .one()
            )
            session.commit()
        except DBAPIError:
            session.rollback()
            raise
    return StateRow(
        row["budget_revision"],
        row["reservation_state"],
        row["reservation_revision"],
        row["claim_id"],
    )


def _run(
    sessions: sessionmaker[Session], statement: TextClause, params: dict[str, object]
) -> RoutineRow:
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
