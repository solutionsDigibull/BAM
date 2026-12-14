"""A real `FinanceExecutor[T]` (`finance_gateway.FinanceExecutor`): a finance-principal SQL session
running `bam_finance.reserve_v1` / `transition_v1` / `settle_v1` as short, independent transactions.

Not wired to any caller: no default instance, no `client.py` change (activation is a separate,
owner-gated step, `docs/security/finance-authority-contract.md` §7, §9, §10). The connection this
runs on is whatever `sessionmaker` it is given; which principal that is (a new, narrowly-scoped
finance-execution LOGIN, see `docs/security/finance-grant-draft.sql`, DRAFT ONLY, not applied) is a
provisioning decision made at wiring time, not by this class.

`saved()` always returns `None`: nothing today ever produces a completed/published result to
replay (the admit-only reserve/claim cutover never reaches `claim`/`publish`, and no ledger/
metering writer exists yet to back a real lookup — the named, blocking precondition in the
contract's §10). `publish` is implemented against the real `settle_v1` routine for completeness
(`FinanceExecutor[T]` requires all five methods) but is not exercised until that clears.

The raw SQL itself lives in `sbam_api.financial_reservations.repositories.routines` (TID251: raw
SQL is confined to `sbam_api/db`, migrations or a `repository.py`/`repositories/` module). This
class only runs those plain, synchronous functions off the event loop (`asyncio.to_thread`, the
same convention `workers/sbam_workers/llm/store.py` uses) and maps the routines' one opaque
refusal (ERRCODE 28000) to `FinanceRefused`; every other failure propagates unchanged.
"""

import asyncio
import uuid

from sbam_api.financial_reservations.repositories import routines
from sbam_api.llm_admission.finance_ports import DispatchRequest
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from sbam_workers.llm.admission_adapter import ProviderCompletion, SavedCompletion
from sbam_workers.llm.finance_gateway import (
    FinanceRefused,
    FinanceState,
    PublishCall,
    ReserveCall,
    RoutineResult,
    TransitionCall,
)


def _refused(exc: DBAPIError) -> bool:
    return getattr(getattr(exc, "orig", None), "sqlstate", None) == "28000"


class SqlFinanceExecutor[T]:
    """One finance-principal `sessionmaker`; every call opens, uses and closes its own session."""

    def __init__(self, sessions: sessionmaker[Session]) -> None:
        self.sessions = sessions

    async def state(
        self, account_id: uuid.UUID, currency: str, reservation_id: uuid.UUID
    ) -> FinanceState:
        budget_revision, reservation = await asyncio.gather(
            asyncio.to_thread(routines.budget_revision, self.sessions, account_id, currency),
            asyncio.to_thread(routines.reservation_state, self.sessions, reservation_id),
        )
        if reservation is None:
            return FinanceState(budget_revision)
        return FinanceState(
            budget_revision, reservation.revision, reservation.state, reservation.claim_id
        )

    async def saved(self, request: DispatchRequest) -> SavedCompletion[T] | None:
        return None  # see module docstring: no completed-result store exists yet

    async def reserve(self, call: ReserveCall) -> RoutineResult:
        try:
            row = await asyncio.to_thread(
                routines.reserve,
                self.sessions,
                account_id=call.account_id,
                currency=call.currency,
                reservation_id=call.reservation_id,
                dispatch_id=call.dispatch_id,
                amount=call.amount,
                operation_id=call.operation_id,
                expected_revision=call.expected_revision,
            )
        except DBAPIError as exc:
            if _refused(exc):
                raise FinanceRefused from exc
            raise
        return RoutineResult(
            row.outcome, row.reservation_id, row.reservation_revision, row.budget_revision
        )

    async def transition(self, call: TransitionCall) -> RoutineResult:
        try:
            row = await asyncio.to_thread(
                routines.transition,
                self.sessions,
                account_id=call.account_id,
                currency=call.currency,
                reservation_id=call.reservation_id,
                operation_id=call.operation_id,
                expected_reservation_revision=call.expected_reservation_revision,
                expected_budget_revision=call.expected_budget_revision,
                kind=call.kind,
                claim_id=call.claim_id,
            )
        except DBAPIError as exc:
            if _refused(exc):
                raise FinanceRefused from exc
            raise
        return RoutineResult(
            row.outcome, row.reservation_id, row.reservation_revision, row.budget_revision
        )

    async def publish(self, call: PublishCall, completion: ProviderCompletion[T]) -> RoutineResult:
        try:
            row = await asyncio.to_thread(
                routines.settle,
                self.sessions,
                account_id=call.account_id,
                currency=call.currency,
                reservation_id=call.reservation_id,
                operation_id=call.operation_id,
                claim_id=call.claim_id,
                result_sha256=call.result_sha256,
            )
        except DBAPIError as exc:
            if _refused(exc):
                raise FinanceRefused from exc
            raise
        return RoutineResult(
            row.outcome, row.reservation_id, row.reservation_revision, row.budget_revision
        )
