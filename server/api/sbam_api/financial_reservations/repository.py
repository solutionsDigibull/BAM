"""Disabled owner-only account admission, retained events and exact ledger reconciliation.

Acquire R1 before tenant/project guards. Caller owns ONE root and all current actor checks,
audit/outbox and commit. No RPC/terminal-provider settlement or worker routing is enabled.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import cast

from sbam_contracts.canonical import sha256_of
from sqlalchemy import select
from sqlalchemy.orm import Session

from sbam_api.accounting.expenses import ExpenseKind, ExpenseStatement, money_decimal, money_units
from sbam_api.accounting.ledger.models import ExpenseEvent, ExpensePosting, ExpenseReceipt
from sbam_api.accounting.models import DispatchPriceRecord, FinancialAccount
from sbam_api.accounting.repository import PriceCatalog
from sbam_api.consumer_inbox.repositories.expense_source import _attribution
from sbam_api.core.ids import uuid7
from sbam_api.financial_reservations import exposure
from sbam_api.financial_reservations.exposure import (
    BudgetSnapshot,
    ExposureError,
    HoldState,
    Reservation,
    exposure_units,
)
from sbam_api.financial_reservations.models import (
    FinancialBudget,
    FinancialBudgetEvent,
    FinancialReservation,
)
from sbam_api.metering.identity import PhysicalEventKey, _uuid
from sbam_api.metering.models import UsageObservation


@dataclass(frozen=True, slots=True)
class ExposureResult:
    outcome: str
    event_id: uuid.UUID
    reservation_id: uuid.UUID | None
    revision: int


class FinancialExposureRepository:
    def __init__(self, session: Session, *, clock: Callable[[], datetime]) -> None:
        self.session, self.clock = session, clock
        self._root = session.get_transaction()
        self._connection = session.connection() if self._root is not None else None
        self._physical_root = (
            self._connection.get_transaction() if self._connection is not None else None
        )
        self._budget: FinancialBudget | None = None

    def _check(self) -> None:
        if (
            self._root is None
            or self.session.get_transaction() is not self._root
            or not self._root.is_active
            or self._connection is None
            or self._connection.get_transaction() is not self._physical_root
            or self._physical_root is None
            or not self._physical_root.is_active
        ):
            raise ExposureError("same active caller-owned financial root required")

    def acquire(self, account_id: uuid.UUID, currency: str) -> None:
        """R1: FinancialAccount UPDATE then budget UPDATE. Must precede R2 tenant guards."""
        self._check()
        _uuid(account_id)
        if self._budget is not None or self.session.in_nested_transaction():
            raise ExposureError("acquire financial parents once before business savepoints")
        if self.session.new or self.session.dirty or self.session.deleted:
            raise ExposureError("financial lock acquisition requires clean session")
        account = self.session.scalar(
            select(FinancialAccount.id)
            .where(FinancialAccount.id == account_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        budget = self.session.scalar(
            select(FinancialBudget)
            .where(
                FinancialBudget.financial_account_id == account_id,
                FinancialBudget.currency == currency,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if account is None or budget is None:
            raise ExposureError("explicit current financial account policy missing")
        self._budget = budget

    def _state(self, *, reconciled: bool = False) -> BudgetSnapshot:
        self._check()
        row = self._budget
        if row is None:
            raise ExposureError("financial parents have not been acquired")
        return BudgetSnapshot(
            row.id,
            row.financial_account_id,
            row.currency,
            row.cap,
            row.net_expense,
            row.held,
            row.policy_sha256,
            row.revision,
            reconciled,
        )

    def _instant(self) -> datetime:
        now = self.clock()
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ExposureError("aware current server clock required")
        return now.astimezone(UTC)

    def _prior(self, operation_id: uuid.UUID, fingerprint: str) -> ExposureResult | None:
        _uuid(operation_id)
        budget = self._state()
        row = self.session.scalar(
            select(FinancialBudgetEvent).where(
                FinancialBudgetEvent.budget_id == budget.budget_id,
                FinancialBudgetEvent.operation_id == operation_id,
            )
        )
        if row is None:
            return None
        if row.fingerprint != fingerprint:
            raise ExposureError("financial operation identity has different content")
        # Historical replay is not fresh actor authorization or dispatch permission.
        return ExposureResult("REPLAY", row.id, row.reservation_id, row.revision)

    def _append(
        self,
        snapshot: BudgetSnapshot,
        operation_id: uuid.UUID,
        fingerprint: str,
        kind: str,
        *,
        hold: FinancialReservation | None = None,
        posting_id: uuid.UUID | None = None,
    ) -> ExposureResult:
        before = self._state()
        row = self._budget
        if row is None:
            raise ExposureError("financial parents unavailable")
        row.held, row.net_expense, row.revision = (
            snapshot.held,
            snapshot.net_expense,
            snapshot.revision,
        )
        self.session.flush()
        event = FinancialBudgetEvent(
            id=uuid7(),
            budget_id=row.id,
            operation_id=operation_id,
            fingerprint=fingerprint,
            kind=kind,
            revision=row.revision,
            reservation_id=hold.id if hold else None,
            reservation_revision=hold.revision if hold else None,
            posting_id=posting_id,
            next_state=hold.state if hold else None,
            held_delta=money_decimal(exposure_units(row.held) - exposure_units(before.held)),
            expense_delta=money_decimal(
                exposure_units(row.net_expense) - exposure_units(before.net_expense)
            ),
            held_after=row.held,
            expense_after=row.net_expense,
            recorded_at=self._instant(),
        )
        self.session.add(event)
        self.session.flush()
        self._check()
        return ExposureResult("APPLIED", event.id, event.reservation_id, event.revision)

    def reconcile(self, *, limit: int = 100) -> int:
        """All accepted unapplied facts or fail before mutation; never first-page admission."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ExposureError("bounded complete reconciliation required")
        state = self._state()
        applied = (
            select(FinancialBudgetEvent.id)
            .where(
                FinancialBudgetEvent.budget_id == state.budget_id,
                FinancialBudgetEvent.posting_id == ExpensePosting.id,
            )
            .exists()
        )
        postings = self.session.scalars(
            select(ExpensePosting)
            .join(ExpenseEvent, ExpenseEvent.id == ExpensePosting.event_id)
            .where(
                ExpenseEvent.financial_account_id == state.financial_account_id,
                ExpenseEvent.currency == state.currency,
                ~applied,
            )
            .order_by(ExpensePosting.event_id, ExpensePosting.sequence)
            .limit(limit + 1)
            .execution_options(populate_existing=True)
        ).all()
        if len(postings) > limit:
            raise ExposureError("unreconciled expense backlog exceeds transaction bound")
        for posting in postings:
            economic = self.session.get(ExpenseEvent, posting.event_id, populate_existing=True)
            raw = self.session.get(UsageObservation, posting.observation_id, populate_existing=True)
            receipt = self.session.get(
                ExpenseReceipt, (posting.id, posting.observation_id), populate_existing=True
            )
            if economic is None or raw is None or receipt is None:
                raise ExposureError("retained economic source incomplete")
            attribution = _attribution(economic.attribution)
            key = PhysicalEventKey(
                raw.producer_id, raw.source_generation, raw.external_event_key, raw.revision
            )
            command = ExpenseStatement(
                economic.financial_account_id,
                economic.source_generation,
                economic.economic_key,
                posting.source_revision,
                posting.observation_id,
                attribution,
                economic.currency,
                posting.target_amount,
                cast(ExpenseKind, posting.kind),
                posting.economic_evidence_sha256,
                posting.sequence - 1,
            )
            if (
                not isinstance(raw.payload, dict)
                or sha256_of(raw.payload) != raw.fingerprint
                or raw.identity_digest != key.digest()
                or raw.payload.get("key") != key.digest()
                or raw.payload.get("attribution") != economic.attribution
                or raw.payload.get("evidence_sha256") is None
                or receipt.observation_fingerprint != raw.fingerprint
                or receipt.verifier_version != posting.verifier_version
                or command.fingerprint() != posting.fingerprint
                or exposure_units(posting.delta)
                != money_units(posting.target_amount) - money_units(posting.before_amount)
            ):
                raise ExposureError("retained economic evidence inconsistent")
            current = self._state()
            next_state = exposure.apply_actual_delta(
                current, expected_revision=current.revision, signed_delta=posting.delta
            )
            fingerprint = sha256_of(
                [
                    "bam.financial-expense-application/v1",
                    str(posting.id),
                    posting.fingerprint,
                    raw.fingerprint,
                ]
            )
            self._append(
                next_state,
                uuid.uuid5(uuid.NAMESPACE_URL, "bam.financial.expense:" + str(posting.id)),
                fingerprint,
                "EXPENSE",
                posting_id=posting.id,
            )
        return len(postings)

    def reserve(
        self,
        reservation_id: uuid.UUID,
        dispatch_id: uuid.UUID,
        amount: Decimal,
        *,
        operation_id: uuid.UUID,
        expected_revision: int,
    ) -> ExposureResult:
        _uuid(reservation_id)
        _uuid(dispatch_id)
        _uuid(operation_id)
        exposure._revision(expected_revision)
        entry_revision = self._state().revision
        self.reconcile()
        state = self._state(reconciled=True)
        dispatch = self.session.get(DispatchPriceRecord, dispatch_id, populate_existing=True)
        if dispatch is None or dispatch.financial_account_id != state.financial_account_id:
            raise ExposureError("original dispatch financial binding missing")
        price = PriceCatalog(self.session).get(dispatch.price_version_id)
        pricing_at = dispatch.pricing_at
        if pricing_at.utcoffset() is None:
            pricing_at = pricing_at.replace(tzinfo=UTC)
        attribution = _attribution(dispatch.attribution)
        if (
            price.currency != state.currency
            or price.fingerprint() != dispatch.price_fingerprint
            or price.financial_account_id != state.financial_account_id
            or price.model != dispatch.model
            or not price.effective_from <= pricing_at < price.effective_until
            or attribution.tenant_id != dispatch.tenant_id
        ):
            raise ExposureError("original dispatch price binding invalid")
        now = self._instant()
        hold = Reservation(
            reservation_id,
            state.budget_id,
            state.financial_account_id,
            dispatch_id,
            attribution,
            state.currency,
            amount,
            dispatch.price_fingerprint,
            state.policy_sha256,
            HoldState.HELD,
            1,
            now,
            now,
        )
        fingerprint = hold.admission_fingerprint()
        prior = self._prior(operation_id, fingerprint)
        if prior is not None:
            return prior
        existing = self.session.scalar(
            select(FinancialReservation.id).where(FinancialReservation.dispatch_id == dispatch_id)
        )
        if existing is not None:
            raise ExposureError("dispatch already reserved; use original operation replay")
        if entry_revision != expected_revision:
            raise ExposureError("stale financial admission revision")
        changed = exposure.admit(state, hold, expected_revision=state.revision)
        row = FinancialReservation(
            id=hold.reservation_id,
            budget_id=hold.budget_id,
            dispatch_id=hold.dispatch_id,
            tenant_id=hold.attribution.tenant_id,
            amount=hold.amount,
            admission_sha256=fingerprint,
            state=hold.state.value,
            revision=1,
            claim_id=None,
            admitted_at=now,
            changed_at=now,
        )
        self.session.add(row)
        self.session.flush()
        return self._append(changed, operation_id, fingerprint, "ADMIT", hold=row)

    def transition(
        self,
        reservation_id: uuid.UUID,
        *,
        operation_id: uuid.UUID,
        expected_revision: int,
        expected_budget_revision: int,
        kind: str,
        claim_id: uuid.UUID | None = None,
    ) -> ExposureResult:
        _uuid(reservation_id)
        _uuid(operation_id)
        exposure._revision(expected_revision)
        exposure._revision(expected_budget_revision)
        state = self._state()
        row = self.session.scalar(
            select(FinancialReservation)
            .where(
                FinancialReservation.id == reservation_id,
                FinancialReservation.budget_id == state.budget_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise ExposureError("retained financial reservation missing")
        fingerprint = sha256_of(
            [
                "bam.financial-transition/v1",
                str(reservation_id),
                kind,
                str(expected_revision),
                str(claim_id) if claim_id else None,
            ]
        )
        prior = self._prior(operation_id, fingerprint)
        if prior is not None:
            return prior
        if state.revision != expected_budget_revision or row.revision != expected_revision:
            raise ExposureError("stale retained financial transition revision")
        if kind not in ("CLAIM", "UNCERTAIN", "CANCEL"):
            raise ExposureError("terminal settlement requires reviewed provider resolution")
        now = self._instant()
        changed_at = row.changed_at
        if changed_at.utcoffset() is None:
            changed_at = changed_at.replace(tzinfo=UTC)
        if now < changed_at:
            raise ExposureError("financial transition clock regressed")
        held = state.held
        if kind == "CLAIM" and row.state == "HELD" and claim_id is not None:
            _uuid(claim_id)
            row.state, row.claim_id = "CLAIMED", claim_id
        elif kind == "UNCERTAIN" and row.state == "CLAIMED" and row.claim_id == claim_id:
            row.state = "UNCERTAIN"
        elif kind == "CANCEL" and row.state == "HELD" and claim_id is None:
            row.state = "RELEASED"
            held = money_decimal(exposure_units(state.held) - money_units(row.amount))
        else:
            raise ExposureError("claimed/unknown exposure cannot refund or change claimant")
        row.revision += 1
        row.changed_at = now
        self.session.flush()
        changed = BudgetSnapshot(
            state.budget_id,
            state.financial_account_id,
            state.currency,
            state.cap,
            state.net_expense,
            held,
            state.policy_sha256,
            state.revision + 1,
            False,
        )
        return self._append(changed, operation_id, fingerprint, kind, hold=row)
