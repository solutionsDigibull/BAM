"""Disabled finance verification ports and exact planning, not an authenticated adapter.

Certificates are accepted ONLY from an operator-enrolled trusted verifier implementation.
Constructing these internal values/hashes is not authentication. RPC verification happens
outside SQL locks; current enrollment/revisions/clock must be rechecked under the joined
command before a future private SQL adapter persists the result. No SQL/provider I/O here.
"""

import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from typing import Protocol

from sbam_contracts.canonical import sha256_of

from sbam_api.accounting.expenses import ExpenseStatement, money_decimal, money_units
from sbam_api.financial_reservations.exposure import (
    BudgetSnapshot,
    ExposureError,
    HoldState,
    Reservation,
    _guard,
    _hash,
    _instant,
    _revision,
    exposure_units,
)
from sbam_api.metering.identity import Attribution, _identifier, _uuid
from sbam_api.metering.pricing import DispatchPriceBinding, PriceVersion, _scaled


class Capability(StrEnum):
    BOUND = "BOUND"
    TERMINAL = "TERMINAL"


@dataclass(frozen=True, slots=True)
class VerifierEnrollment:
    authority_id: uuid.UUID
    financial_account_id: uuid.UUID
    generation: int
    key_version: str
    capabilities: frozenset[Capability]
    valid_from: datetime
    valid_until: datetime

    def __post_init__(self) -> None:
        _uuid(self.authority_id)
        _uuid(self.financial_account_id)
        _revision(self.generation)
        _identifier(self.key_version, 160)
        if (
            not isinstance(self.capabilities, frozenset)
            or not self.capabilities
            or any(not isinstance(value, Capability) for value in self.capabilities)
        ):
            raise ExposureError("explicit immutable verifier capabilities required")
        object.__setattr__(self, "valid_from", _instant(self.valid_from))
        object.__setattr__(self, "valid_until", _instant(self.valid_until))
        if self.valid_from >= self.valid_until:
            raise ExposureError("nonempty enrollment interval required")


@dataclass(frozen=True, slots=True)
class DispatchRequest:
    invocation_id: uuid.UUID
    dispatch_id: uuid.UUID
    request_sha256: str
    mode_generation: int
    attribution: Attribution
    price: DispatchPriceBinding

    def __post_init__(self) -> None:
        _uuid(self.invocation_id)
        _uuid(self.dispatch_id)
        _hash(self.request_sha256)
        _revision(self.mode_generation)
        if not isinstance(self.price, DispatchPriceBinding) or not isinstance(
            self.attribution, Attribution
        ):
            raise ExposureError("retained price and attribution required")
        if self.attribution.tenant_id is None or self.attribution.attempt_id != self.dispatch_id:
            raise ExposureError("exact tenant-owned original dispatch required")

    def fingerprint(self) -> str:
        scope = self.attribution
        price = self.price
        return sha256_of(
            [
                "bam.finance-dispatch/v1",
                str(self.invocation_id),
                str(self.dispatch_id),
                self.request_sha256,
                str(self.mode_generation),
                [
                    str(v) if v is not None else None
                    for v in (
                        scope.tenant_id,
                        scope.project_id,
                        scope.user_id,
                        scope.run_id,
                        scope.attempt_id,
                    )
                ],
                str(price.financial_account_id),
                str(price.price_version_id),
                price.price_fingerprint,
                price.model,
                price.pricing_at.isoformat(timespec="microseconds"),
            ]
        )


@dataclass(frozen=True, slots=True)
class Attestation:
    """Authenticated adapter result, never a self-asserted caller boolean."""

    authority_id: uuid.UUID
    enrollment_generation: int
    key_version: str
    request_fingerprint: str
    evidence_sha256: str
    verified_at: datetime
    valid_until: datetime

    def __post_init__(self) -> None:
        _uuid(self.authority_id)
        _revision(self.enrollment_generation)
        _identifier(self.key_version, 160)
        _hash(self.request_fingerprint)
        _hash(self.evidence_sha256)
        object.__setattr__(self, "verified_at", _instant(self.verified_at))
        object.__setattr__(self, "valid_until", _instant(self.valid_until))
        if not self.verified_at < self.valid_until <= self.verified_at + timedelta(seconds=60):
            raise ExposureError("bounded fresh verification interval required")


def _verified(
    enrollment: VerifierEnrollment,
    attestation: Attestation,
    capability: Capability,
    account: uuid.UUID,
    fingerprint: str,
    now: datetime,
) -> datetime:
    instant = _instant(now)
    if not isinstance(enrollment, VerifierEnrollment) or not isinstance(attestation, Attestation):
        raise ExposureError("operator enrollment and authenticated verifier receipt required")
    if (
        enrollment.authority_id != attestation.authority_id
        or enrollment.generation != attestation.enrollment_generation
        or enrollment.key_version != attestation.key_version
        or enrollment.financial_account_id != account
        or capability not in enrollment.capabilities
        or attestation.request_fingerprint != fingerprint
        or not enrollment.valid_from <= attestation.verified_at <= instant
        or not instant < min(enrollment.valid_until, attestation.valid_until)
    ):
        raise ExposureError("stale, untrusted or mismatched financial verification")
    return instant


@dataclass(frozen=True, slots=True)
class MeterCeiling:
    meter_version: str
    unit: str
    quantity: Decimal

    def __post_init__(self) -> None:
        _identifier(self.meter_version, 160)
        _identifier(self.unit, 64)
        units = _scaled(self.quantity, 28, 9)
        if self.unit == "TOKEN" and units % 10**9:
            raise ExposureError("discrete token ceilings must be exact whole tokens")


@dataclass(frozen=True, slots=True)
class BoundCertificate:
    attestation: Attestation
    meters: tuple[MeterCeiling, ...]
    maximum_billable_requests: int
    maximum_fee_per_request: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.attestation, Attestation):
            raise ExposureError("authenticated bound receipt required")
        if (
            not isinstance(self.meters, tuple)
            or not 1 <= len(self.meters) <= 64
            or any(not isinstance(m, MeterCeiling) for m in self.meters)
        ):
            raise ExposureError("complete bounded immutable meter ceilings required")
        if len({m.meter_version for m in self.meters}) != len(self.meters):
            raise ExposureError("duplicate bound meter")
        if type(self.maximum_billable_requests) is not int or not (
            1 <= self.maximum_billable_requests <= 256
        ):
            raise ExposureError("explicit bounded provider retry/fanout ceiling required")
        if money_units(self.maximum_fee_per_request) < 0:
            raise ExposureError("nonnegative exact fee ceiling required")


def admission_bound(
    request: DispatchRequest,
    price: PriceVersion,
    certificate: BoundCertificate,
    enrollment: VerifierEnrollment,
    *,
    now: datetime,
) -> Decimal:
    """Conservative ceiling: price every category independently, NEVER subtract subsets.

    The enrolled adapter must attest COMPLETE pricing/route/fee/retry coverage. If it cannot,
    it returns None instead of inventing a zero ceiling. This arithmetic does not prove it.
    """
    if (
        not isinstance(request, DispatchRequest)
        or not isinstance(price, PriceVersion)
        or not isinstance(certificate, BoundCertificate)
    ):
        raise ExposureError("typed original request, price and complete bound required")
    instant = _verified(
        enrollment,
        certificate.attestation,
        Capability.BOUND,
        request.price.financial_account_id,
        request.fingerprint(),
        now,
    )
    binding = request.price
    if (
        price.id != binding.price_version_id
        or price.financial_account_id != binding.financial_account_id
        or price.fingerprint() != binding.price_fingerprint
        or price.model != binding.model
        or not price.effective_from <= binding.pricing_at <= instant < price.effective_until
    ):
        raise ExposureError("current exact retained price binding required")
    meters = {m.meter_version: m for m in certificate.meters}
    if set(meters) != {rule.meter_version for rule in price.rules}:
        raise ExposureError("missing or unreviewed billable meter ceiling")
    total = Fraction(money_units(certificate.maximum_fee_per_request), 10**12)
    for rule in price.rules:
        ceiling = meters[rule.meter_version]
        if ceiling.unit != rule.unit:
            raise ExposureError("meter unit mismatch")
        total += Fraction(ceiling.quantity) * Fraction(rule.rate_amount) / rule.units_per_rate
    # Round UP exactly once, independent of Decimal context. Overlapping subset meters are
    # intentionally overreserved; the estimate's half-even/subtraction rules are not a bound.
    scaled = total * certificate.maximum_billable_requests * 10**12
    units = -(-scaled.numerator // scaled.denominator)
    result = money_decimal(units)
    money_units(result)  # refuse NUMERIC(28,12) overflow before a SQL effect
    return result


@dataclass(frozen=True, slots=True)
class RetainedEffect:
    posting_id: uuid.UUID
    statement: ExpenseStatement

    def __post_init__(self) -> None:
        _uuid(self.posting_id)
        if not isinstance(self.statement, ExpenseStatement):
            raise ExposureError("verified retained economic statement required")


class AttemptClosure(StrEnum):
    VERIFIED_FINAL = "VERIFIED_FINAL"
    VERIFIED_ZERO = "VERIFIED_ZERO"
    VERIFIED_UNSENT = "VERIFIED_UNSENT"
    UNKNOWN = "UNKNOWN"
    INCOMPLETE = "INCOMPLETE"


@dataclass(frozen=True, slots=True)
class InvocationAttempt:
    """One actual retained attempt census row, not a caller-selected list of successes."""

    dispatch_id: uuid.UUID
    ordinal: int
    revision: int
    request_sha256: str
    closure: AttemptClosure
    reservation_id: uuid.UUID | None
    reservation_revision: int | None
    claim_id: uuid.UUID | None
    reconciliation_sha256: str | None

    def __post_init__(self) -> None:
        _uuid(self.dispatch_id)
        _revision(self.ordinal)
        _revision(self.revision)
        _hash(self.request_sha256)
        if self.revision > 2**53 - 1:
            raise ExposureError("census revision exceeds exact canonical integer range")
        if not isinstance(self.closure, AttemptClosure):
            raise ExposureError("explicit retained per-attempt closure required")
        if (self.reservation_id is None) != (self.reservation_revision is None):
            raise ExposureError("exact retained reservation identity/revision pair required")
        if self.reservation_id is not None:
            _uuid(self.reservation_id)
            _revision(self.reservation_revision)  # type: ignore[arg-type]
            if self.reservation_revision is not None and self.reservation_revision > 2**53 - 1:
                raise ExposureError("census reservation revision exceeds canonical integer range")
        if self.claim_id is not None:
            _uuid(self.claim_id)
        if self.closure in (AttemptClosure.VERIFIED_FINAL, AttemptClosure.VERIFIED_ZERO):
            if self.claim_id is None or self.reservation_id is None:
                raise ExposureError("final claimed attempt must retain its reservation and claim")
        if self.closure is AttemptClosure.VERIFIED_UNSENT and self.claim_id is not None:
            raise ExposureError("claimed effect cannot be called unsent")
        if self.closure not in (AttemptClosure.UNKNOWN, AttemptClosure.INCOMPLETE):
            if self.reconciliation_sha256 is None:
                raise ExposureError("verified attempt needs retained closure evidence")
        if self.reconciliation_sha256 is not None:
            _hash(self.reconciliation_sha256)


@dataclass(frozen=True, slots=True)
class InvocationReconciliation:
    invocation_id: uuid.UUID
    attempts: tuple[InvocationAttempt, ...]
    retained_attempt_count: int

    def __post_init__(self) -> None:
        _uuid(self.invocation_id)
        if not isinstance(self.attempts, tuple) or any(
            not isinstance(a, InvocationAttempt) for a in self.attempts
        ):
            raise ExposureError("immutable retained invocation attempt census required")
        if (
            type(self.retained_attempt_count) is not int
            or not 1 <= self.retained_attempt_count <= 100
            or len(self.attempts) != self.retained_attempt_count
            or len({a.dispatch_id for a in self.attempts}) != len(self.attempts)
            or sorted(a.ordinal for a in self.attempts) != list(range(1, len(self.attempts) + 1))
        ):
            raise ExposureError(
                "complete bounded census with original contiguous ordinals required"
            )

    def fingerprint(self) -> str:
        return sha256_of(
            [
                "bam.invocation-reconciliation/v1",
                str(self.invocation_id),
                self.retained_attempt_count,
                [
                    [
                        str(a.dispatch_id),
                        a.ordinal,
                        a.revision,
                        a.request_sha256,
                        a.closure.value,
                        str(a.reservation_id) if a.reservation_id is not None else None,
                        a.reservation_revision,
                        str(a.claim_id) if a.claim_id is not None else None,
                        a.reconciliation_sha256,
                    ]
                    for a in sorted(self.attempts, key=lambda a: a.ordinal)
                ],
            ]
        )

    def require_complete(self) -> None:
        if any(
            a.closure in (AttemptClosure.UNKNOWN, AttemptClosure.INCOMPLETE) for a in self.attempts
        ):
            raise ExposureError(
                "invocation contains unknown/incomplete attempts; retain every hold"
            )


@dataclass(frozen=True, slots=True)
class TerminalRequest:
    request: DispatchRequest
    reservation: Reservation
    effects: tuple[RetainedEffect, ...]
    reconciliation_sha256: str
    invocation_reconciliation: InvocationReconciliation

    def __post_init__(self) -> None:
        if not isinstance(self.request, DispatchRequest) or not isinstance(
            self.reservation, Reservation
        ):
            raise ExposureError("original dispatch and retained claimed exposure required")
        _hash(self.reconciliation_sha256)
        if (
            not isinstance(self.effects, tuple)
            or len(self.effects) > 100
            or any(not isinstance(e, RetainedEffect) for e in self.effects)
        ):
            raise ExposureError("bounded complete retained effect set required")
        hold, request = self.reservation, self.request
        if (
            hold.dispatch_id != request.dispatch_id
            or hold.financial_account_id != request.price.financial_account_id
            or hold.price_sha256 != request.price.price_fingerprint
            or hold.attribution != request.attribution
            or hold.state not in (HoldState.CLAIMED, HoldState.UNCERTAIN)
            or hold.claim_id is None
        ):
            raise ExposureError("exact original claimed financial binding required")
        census = self.invocation_reconciliation
        if (
            not isinstance(census, InvocationReconciliation)
            or census.invocation_id != request.invocation_id
        ):
            raise ExposureError("exact original invocation census required")
        target = next((a for a in census.attempts if a.dispatch_id == request.dispatch_id), None)
        if (
            target is None
            or target.request_sha256 != request.request_sha256
            or target.reservation_id != hold.reservation_id
            or target.reservation_revision != hold.revision
            or target.claim_id != hold.claim_id
            or target.reconciliation_sha256 != self.reconciliation_sha256
        ):
            raise ExposureError(
                "target claim/request/reconciliation does not match invocation census"
            )
        identities = set()
        postings = set()
        for effect in self.effects:
            fact = effect.statement
            identity = (fact.source_generation, fact.economic_key)
            if identity in identities or effect.posting_id in postings:
                raise ExposureError("duplicate economic effect; observations are not expenses")
            identities.add(identity)
            postings.add(effect.posting_id)
            if (
                fact.financial_account_id != hold.financial_account_id
                or fact.currency != hold.currency
                or fact.attribution != hold.attribution
            ):
                raise ExposureError("economic effect account/currency/attribution mismatch")

    def actual_total(self) -> Decimal:
        return money_decimal(sum(money_units(e.statement.target_amount) for e in self.effects))

    def fingerprint(self) -> str:
        hold = self.reservation
        return sha256_of(
            [
                "bam.terminal-financial-request/v1",
                self.request.fingerprint(),
                hold.admission_fingerprint(),
                hold.state.value,
                str(hold.revision),
                str(hold.claim_id),
                self.reconciliation_sha256,
                self.invocation_reconciliation.fingerprint(),
                sorted(
                    (str(e.posting_id), e.statement.fingerprint(), e.statement.expected_sequence)
                    for e in self.effects
                ),
            ]
        )


class TerminalStatus(StrEnum):
    FINALIZED = "FINALIZED"
    VERIFIED_ZERO = "VERIFIED_ZERO"
    UNKNOWN = "UNKNOWN"
    PARTIAL = "PARTIAL"


@dataclass(frozen=True, slots=True)
class TerminalCertificate:
    attestation: Attestation
    status: TerminalStatus
    actual_total: Decimal | None

    def __post_init__(self) -> None:
        if not isinstance(self.attestation, Attestation) or not isinstance(
            self.status, TerminalStatus
        ):
            raise ExposureError("typed terminal verification required")
        if self.status in (TerminalStatus.UNKNOWN, TerminalStatus.PARTIAL):
            if self.actual_total is not None:
                raise ExposureError("uncertain liability cannot masquerade as a final zero/total")
        elif self.actual_total is None:
            raise ExposureError("explicit complete actual total required")
        else:
            exposure_units(self.actual_total)
            if self.status is TerminalStatus.FINALIZED and self.actual_total == 0:
                raise ExposureError("zero settlement requires the explicit verified-zero status")
            if self.status is TerminalStatus.VERIFIED_ZERO and self.actual_total != 0:
                raise ExposureError("verified zero requires an explicit exact zero")


@dataclass(frozen=True, slots=True)
class ResolutionPlan:
    """Not a persisted settlement or permission to release a hold; SQL CAS/receipt still needed."""

    reservation_id: uuid.UUID
    expected_reservation_revision: int
    claim_id: uuid.UUID
    terminal_fingerprint: str
    next_budget: BudgetSnapshot


def plan_resolution(
    terminal: TerminalRequest,
    certificate: TerminalCertificate,
    enrollment: VerifierEnrollment,
    snapshot: BudgetSnapshot,
    *,
    expected_budget_revision: int,
    expected_reservation_revision: int,
    now: datetime,
) -> ResolutionPlan:
    if not isinstance(terminal, TerminalRequest) or not isinstance(
        certificate, TerminalCertificate
    ):
        raise ExposureError("typed terminal request and authenticated result required")
    terminal.invocation_reconciliation.require_complete()
    target = next(
        a
        for a in terminal.invocation_reconciliation.attempts
        if a.dispatch_id == terminal.request.dispatch_id
    )
    expected_closure = (
        AttemptClosure.VERIFIED_ZERO
        if certificate.status is TerminalStatus.VERIFIED_ZERO
        else AttemptClosure.VERIFIED_FINAL
    )
    if (
        certificate.status in (TerminalStatus.FINALIZED, TerminalStatus.VERIFIED_ZERO)
        and target.closure is not expected_closure
    ):
        raise ExposureError("target census closure and explicit terminal status disagree")
    hold = terminal.reservation
    _guard(snapshot, hold, expected_budget_revision)
    _revision(expected_reservation_revision)
    instant = _verified(
        enrollment,
        certificate.attestation,
        Capability.TERMINAL,
        hold.financial_account_id,
        terminal.fingerprint(),
        now,
    )
    if (
        hold.revision != expected_reservation_revision
        or not snapshot.reconciled
        or instant < hold.changed_at
        or certificate.status not in (TerminalStatus.FINALIZED, TerminalStatus.VERIFIED_ZERO)
        or certificate.actual_total != terminal.actual_total()
    ):
        raise ExposureError("incomplete, stale or unreconciled terminal evidence; retain exposure")
    remaining = exposure_units(snapshot.held) - money_units(hold.amount)
    if remaining < 0 or hold.claim_id is None:
        raise ExposureError("claimed exposure is not covered by the retained projection")
    return ResolutionPlan(
        hold.reservation_id,
        hold.revision,
        hold.claim_id,
        sha256_of(
            [
                terminal.fingerprint(),
                certificate.status.value,
                str(exposure_units(certificate.actual_total)),
                certificate.attestation.evidence_sha256,
                str(certificate.attestation.authority_id),
                str(certificate.attestation.enrollment_generation),
                certificate.attestation.key_version,
            ]
        ),
        replace(snapshot, held=money_decimal(remaining), revision=snapshot.revision + 1),
    )


class FinanceVerifier(Protocol):
    """Trusted deployment adapter: authenticated sources, complete effect coverage, no SQL locks.

    Return None for missing capabilities/ambiguous evidence. No default implementation,
    environment auto-enrollment or self-authorizing financial worker exists here.
    """

    def bound(self, request: DispatchRequest, price: PriceVersion) -> BoundCertificate | None: ...

    def terminal(self, request: TerminalRequest) -> TerminalCertificate | None: ...
