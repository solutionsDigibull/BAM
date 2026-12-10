"""Deterministic exact exposure math; persistence/authority/locks belong to the caller.

No clocks, RPCs, authorization, schema, enabled admission or terminal settlement verifier.
Owner lease expiry never refunds a claimed/uncertain hold. Values are internal, not wire models.
"""

import re
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from sbam_contracts.canonical import HASH_PATTERN, sha256_of

from sbam_api.accounting.expenses import money_decimal, money_units
from sbam_api.metering.identity import Attribution, _uuid
from sbam_api.metering.pricing import _scaled


class ExposureError(ValueError):
    """Refused financial projection/transition; never a customer-facing grant decision."""


def _currency(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"[A-Z]{3}", value) is None:
        raise ExposureError("exact account currency required")


def _hash(value: str) -> None:
    if not isinstance(value, str) or HASH_PATTERN.fullmatch(value) is None:
        raise ExposureError("canonical immutable evidence reference required")


def _revision(value: int) -> None:
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise ExposureError("positive bounded projection revision required")


def _instant(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ExposureError("aware supplied server instant required")
    return value.astimezone(UTC)


def exposure_units(value: Decimal) -> int:
    """NUMERIC(38,12) signed projection; no caller Decimal-context rounding."""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ExposureError("finite exact financial projection required")
    units = _scaled(value.copy_abs(), 38, 12)
    return -units if value.is_signed() and units else units


@dataclass(frozen=True, slots=True)
class BudgetSnapshot:
    budget_id: uuid.UUID
    financial_account_id: uuid.UUID
    currency: str
    cap: Decimal
    net_expense: Decimal
    held: Decimal
    policy_sha256: str
    revision: int
    reconciled: bool

    def __post_init__(self) -> None:
        _uuid(self.budget_id)
        _uuid(self.financial_account_id)
        _currency(self.currency)
        if money_units(self.cap) < 0 or exposure_units(self.held) < 0:
            raise ExposureError("cap and held exposure must be nonnegative")
        exposure_units(self.net_expense)
        _hash(self.policy_sha256)
        _revision(self.revision)
        if type(self.reconciled) is not bool:
            raise ExposureError("explicit reconciliation status required")

    @property
    def over_cap(self) -> bool:
        return exposure_units(self.net_expense) + exposure_units(self.held) > money_units(self.cap)


class HoldState(StrEnum):
    HELD = "HELD"
    CLAIMED = "CLAIMED"
    UNCERTAIN = "UNCERTAIN"
    RELEASED = "RELEASED"
    RESOLVED = "RESOLVED"


@dataclass(frozen=True, slots=True)
class Reservation:
    reservation_id: uuid.UUID
    budget_id: uuid.UUID
    financial_account_id: uuid.UUID
    dispatch_id: uuid.UUID
    attribution: Attribution
    currency: str
    amount: Decimal
    price_sha256: str
    policy_sha256: str
    state: HoldState
    revision: int
    admitted_at: datetime
    changed_at: datetime
    claim_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        for value in (
            self.reservation_id,
            self.budget_id,
            self.financial_account_id,
            self.dispatch_id,
        ):
            _uuid(value)
        if not isinstance(self.attribution, Attribution):
            raise ExposureError("immutable dispatch attribution required")
        if (
            self.attribution.tenant_id is not None
            and self.attribution.attempt_id != self.dispatch_id
        ):
            raise ExposureError("reservation must bind the exact original dispatch attempt")
        _currency(self.currency)
        if money_units(self.amount) < 0:
            raise ExposureError("reservation amount must be nonnegative")
        _hash(self.price_sha256)
        _hash(self.policy_sha256)
        _revision(self.revision)
        if not isinstance(self.state, HoldState):
            raise ExposureError("explicit reservation state required")
        object.__setattr__(self, "admitted_at", _instant(self.admitted_at))
        object.__setattr__(self, "changed_at", _instant(self.changed_at))
        if self.changed_at < self.admitted_at:
            raise ExposureError("reservation clock regressed")
        claimed = self.state in (HoldState.CLAIMED, HoldState.UNCERTAIN, HoldState.RESOLVED)
        if claimed != (self.claim_id is not None):
            raise ExposureError("claim lineage must match exposure state")
        if self.claim_id is not None:
            _uuid(self.claim_id)

    def admission_fingerprint(self) -> str:
        """Immutable command content; retries, state/revision and clocks are excluded."""
        scope = self.attribution
        return sha256_of(
            [
                "bam.financial-reservation/v1",
                str(self.reservation_id),
                str(self.budget_id),
                str(self.financial_account_id),
                str(self.dispatch_id),
                self.currency,
                str(money_units(self.amount)),
                self.price_sha256,
                self.policy_sha256,
                [
                    str(value) if value is not None else None
                    for value in (
                        scope.tenant_id,
                        scope.project_id,
                        scope.user_id,
                        scope.run_id,
                        scope.attempt_id,
                    )
                ],
            ]
        )


def _guard(snapshot: BudgetSnapshot, reservation: Reservation, expected_revision: int) -> None:
    if not isinstance(snapshot, BudgetSnapshot) or not isinstance(reservation, Reservation):
        raise ExposureError("typed retained financial state required")
    _revision(expected_revision)
    if snapshot.revision != expected_revision:
        raise ExposureError("stale financial projection revision")
    if (
        reservation.budget_id != snapshot.budget_id
        or reservation.financial_account_id != snapshot.financial_account_id
        or reservation.currency != snapshot.currency
    ):
        raise ExposureError("reservation financial scope mismatch")


def admit(
    snapshot: BudgetSnapshot, reservation: Reservation, *, expected_revision: int
) -> BudgetSnapshot:
    """Pure new-admission decision. Repository must arbitrate dispatch replay BEFORE this."""
    _guard(snapshot, reservation, expected_revision)
    if not snapshot.reconciled:
        raise ExposureError("unreconciled expense backlog refuses admission")
    if reservation.state is not HoldState.HELD or reservation.revision != 1:
        raise ExposureError("admission requires an initial retained hold")
    if reservation.policy_sha256 != snapshot.policy_sha256:
        raise ExposureError("current financial policy mismatch")
    held = exposure_units(snapshot.held) + money_units(reservation.amount)
    if exposure_units(snapshot.net_expense) + held > money_units(snapshot.cap):
        raise ExposureError("declared financial exposure exceeds cap")
    return replace(snapshot, held=money_decimal(held), revision=snapshot.revision + 1)


def claim(
    reservation: Reservation, *, expected_revision: int, claim_id: uuid.UUID, now: datetime
) -> Reservation:
    """Commit this transition BEFORE dispatch RPC. A claim is never refund proof."""
    _revision(expected_revision)
    _uuid(claim_id)
    instant = _instant(now)
    if reservation.revision != expected_revision or reservation.state is not HoldState.HELD:
        raise ExposureError("claim requires the exact unclaimed reservation revision")
    return replace(
        reservation,
        state=HoldState.CLAIMED,
        claim_id=claim_id,
        revision=reservation.revision + 1,
        changed_at=instant,
    )


def mark_uncertain(
    reservation: Reservation, *, expected_revision: int, claim_id: uuid.UUID, now: datetime
) -> Reservation:
    _revision(expected_revision)
    if (
        reservation.revision != expected_revision
        or reservation.state is not HoldState.CLAIMED
        or reservation.claim_id != claim_id
    ):
        raise ExposureError("uncertainty must bind the exact retained dispatch claim")
    return replace(
        reservation,
        state=HoldState.UNCERTAIN,
        revision=reservation.revision + 1,
        changed_at=_instant(now),
    )


def cancel_unclaimed(
    snapshot: BudgetSnapshot,
    reservation: Reservation,
    *,
    expected_budget_revision: int,
    expected_reservation_revision: int,
    now: datetime,
) -> tuple[BudgetSnapshot, Reservation]:
    """Only a serialized still-HELD intent can be cancelled without provider evidence."""
    _guard(snapshot, reservation, expected_budget_revision)
    _revision(expected_reservation_revision)
    if (
        reservation.revision != expected_reservation_revision
        or reservation.state is not HoldState.HELD
    ):
        raise ExposureError("claimed or uncertain exposure cannot be cancelled/refunded")
    held = exposure_units(snapshot.held) - money_units(reservation.amount)
    if held < 0:
        raise ExposureError("reservation is not covered by the retained projection")
    changed = replace(
        reservation,
        state=HoldState.RELEASED,
        revision=reservation.revision + 1,
        changed_at=_instant(now),
    )
    return replace(snapshot, held=money_decimal(held), revision=snapshot.revision + 1), changed


def apply_actual_delta(
    snapshot: BudgetSnapshot, *, expected_revision: int, signed_delta: Decimal
) -> BudgetSnapshot:
    """Record actual liability even above cap; never implicitly release held exposure.

    Trusted caller must supply a verified retained posting and durable unique event/inbox
    arbitration. Calling this function twice is NOT idempotent and is not ledger ingestion.
    """
    _revision(expected_revision)
    if snapshot.revision != expected_revision:
        raise ExposureError("stale financial projection revision")
    value = exposure_units(snapshot.net_expense) + exposure_units(signed_delta)
    return replace(snapshot, net_expense=money_decimal(value), revision=snapshot.revision + 1)
