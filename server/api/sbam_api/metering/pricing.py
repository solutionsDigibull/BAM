"""Reproducible internal estimates, not provider settlement or customer billing.

No I/O, global clock, price lookup or Decimal-context-dependent arithmetic. Callers must
persist and authenticate dispatch bindings and price documents before using these values.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from fractions import Fraction
from typing import Any

from sbam_contracts.canonical import HASH_PATTERN, sha256_of

from sbam_api.metering.identity import Observation, _identifier, _uuid

POLICY = "bam.usage-estimate/half-even-12/v1"


def _scaled(value: Decimal, precision: int, scale: int) -> int:
    """Exact bounded nonnegative fixed point, rejecting floats and excessive exponents."""
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError("value must be a finite nonnegative Decimal")
    if value == 0:
        return 0
    parts = value.as_tuple()
    exponent = parts.exponent
    if not isinstance(exponent, int):
        raise ValueError("finite exponent required")
    digits = list(parts.digits)
    while digits[-1] == 0:
        digits.pop()
        exponent += 1
    if len(digits) + exponent > precision - scale or exponent < -scale:
        raise ValueError(f"value must fit NUMERIC({precision},{scale}) exactly")
    coefficient = int("".join(str(digit) for digit in digits))
    factor: int = 10 ** (exponent + scale)
    return coefficient * factor


def _decimal(value: int, scale: int) -> Decimal:
    return Decimal((0, tuple(int(d) for d in str(value)), -scale))


def _instant(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("an aware pricing instant is required")
    return value.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class PriceRule:
    meter_version: str
    unit: str
    rate_amount: Decimal
    subtract_meters: tuple[str, ...] = ()
    units_per_rate: int = 1

    def __post_init__(self) -> None:
        _identifier(self.meter_version, 160)
        _identifier(self.unit, 64)
        _scaled(self.rate_amount, 28, 12)
        if type(self.units_per_rate) is not int or not 1 <= self.units_per_rate <= 10**18:
            raise ValueError("price denominator must be an integer from 1 to 10^18")
        if not isinstance(self.subtract_meters, tuple) or len(self.subtract_meters) > 63:
            raise ValueError("subsets must be a bounded immutable tuple")
        for meter in self.subtract_meters:
            _identifier(meter, 160)
        if len(set(self.subtract_meters)) != len(self.subtract_meters):
            raise ValueError("duplicate subset")


@dataclass(frozen=True, slots=True)
class PriceVersion:
    id: uuid.UUID
    financial_account_id: uuid.UUID
    model: str
    currency: str
    effective_from: datetime
    effective_until: datetime
    source_sha256: str
    rules: tuple[PriceRule, ...]

    def __post_init__(self) -> None:
        _uuid(self.id)
        _uuid(self.financial_account_id)
        _identifier(self.model, 200)
        if not isinstance(self.currency, str) or re.fullmatch(r"[A-Z]{3}", self.currency) is None:
            raise ValueError("currency must be an explicit three-letter code")
        start, end = _instant(self.effective_from), _instant(self.effective_until)
        if start >= end:
            raise ValueError("price validity must be a nonempty half-open interval")
        object.__setattr__(self, "effective_from", start)
        object.__setattr__(self, "effective_until", end)
        if not isinstance(self.source_sha256, str) or not HASH_PATTERN.fullmatch(
            self.source_sha256
        ):
            raise ValueError("pricing source hash must be canonical")
        if not isinstance(self.rules, tuple) or not 1 <= len(self.rules) <= 64:
            raise ValueError("price requires an immutable tuple of 1 to 64 rules")
        if any(not isinstance(rule, PriceRule) for rule in self.rules):
            raise ValueError("invalid price rule")
        rules = {rule.meter_version: rule for rule in self.rules}
        if len(rules) != len(self.rules):
            raise ValueError("duplicate meter rule")
        used: set[str] = set()
        for rule in self.rules:
            for child in rule.subtract_meters:
                if child not in rules or child == rule.meter_version:
                    raise ValueError("every subset requires its own distinct price rule")
                subset = rules[child]
                if subset.unit != rule.unit or subset.subtract_meters or child in used:
                    raise ValueError("subsets must be same-unit, disjoint, single-parent leaves")
                used.add(child)

    def canonical_payload(self) -> dict[str, Any]:
        return {
            "schema": POLICY,
            "id": str(self.id),
            "financial_account_id": str(self.financial_account_id),
            "model": self.model,
            "currency": self.currency,
            "effective_from": self.effective_from.isoformat(timespec="microseconds"),
            "effective_until": self.effective_until.isoformat(timespec="microseconds"),
            "source_sha256": self.source_sha256,
            "rules": [
                [
                    rule.meter_version,
                    rule.unit,
                    str(_scaled(rule.rate_amount, 28, 12)),
                    str(rule.units_per_rate),
                    sorted(rule.subtract_meters),
                ]
                for rule in sorted(self.rules, key=lambda rule: rule.meter_version)
            ],
        }

    def fingerprint(self) -> str:
        return sha256_of(self.canonical_payload())


@dataclass(frozen=True, slots=True)
class DispatchPriceBinding:
    price_version_id: uuid.UUID
    price_fingerprint: str
    financial_account_id: uuid.UUID
    model: str
    pricing_at: datetime

    def __post_init__(self) -> None:
        _uuid(self.price_version_id)
        _uuid(self.financial_account_id)
        _identifier(self.model, 200)
        if not isinstance(self.price_fingerprint, str) or not HASH_PATTERN.fullmatch(
            self.price_fingerprint
        ):
            raise ValueError("dispatch price hash must be canonical")
        object.__setattr__(self, "pricing_at", _instant(self.pricing_at))


@dataclass(frozen=True, slots=True)
class PricedLine:
    meter_version: str
    unit: str
    exclusive_quantity: Decimal
    rate_amount: Decimal
    units_per_rate: int
    exact_amount: Fraction


@dataclass(frozen=True, slots=True)
class UsageEstimate:
    observation_fingerprint: str
    physical_event_digest: str
    binding: DispatchPriceBinding
    currency: str
    lines: tuple[PricedLine, ...]
    amount: Decimal
    policy: str = POLICY

    def fingerprint(self) -> str:
        """Quote identity includes source fact, frozen price, pricing instant and exact result."""
        return sha256_of(
            [
                self.policy,
                self.observation_fingerprint,
                self.physical_event_digest,
                str(self.binding.price_version_id),
                self.binding.price_fingerprint,
                str(self.binding.financial_account_id),
                self.binding.model,
                self.binding.pricing_at.isoformat(timespec="microseconds"),
                self.currency,
                str(self.amount),
            ]
        )


def quote_usage(
    observation: Observation, price: PriceVersion, binding: DispatchPriceBinding
) -> UsageEstimate:
    """Require complete DELTA measurements and explicit historical dispatch selection.

    Flat subset relations are reviewed provider semantics, never inferred from meter names.
    This calculator cannot authenticate a source or prove that a provider actually billed it.
    """
    if not isinstance(observation, Observation):
        raise ValueError("validated observation required")
    if not isinstance(price, PriceVersion) or not isinstance(binding, DispatchPriceBinding):
        raise ValueError("validated price and dispatch binding required")
    if (
        binding.price_version_id != price.id
        or binding.price_fingerprint != price.fingerprint()
        or binding.financial_account_id != price.financial_account_id
        or binding.model != price.model
    ):
        raise ValueError("dispatch binding does not match this exact price version")
    if not price.effective_from <= binding.pricing_at < price.effective_until:
        raise ValueError("frozen pricing instant is outside this price version")
    measures = {m.meter_version: m for m in observation.measurements}
    if set(measures) != {rule.meter_version for rule in price.rules}:
        raise ValueError("every measurement requires exactly one explicit rule")
    quantities: dict[str, int] = {}
    for rule in price.rules:
        measurement = measures[rule.meter_version]
        if (
            measurement.quantity is None
            or measurement.quality not in ("REPORTED", "ESTIMATED")
            or measurement.semantics != "DELTA"
            or measurement.unit != rule.unit
        ):
            raise ValueError("pricing requires complete same-unit DELTA quantities")
        quantities[rule.meter_version] = _scaled(measurement.quantity, 28, 9)
    total = Fraction(0)
    lines: list[PricedLine] = []
    for rule in sorted(price.rules, key=lambda rule: rule.meter_version):
        exclusive = quantities[rule.meter_version] - sum(
            quantities[child] for child in rule.subtract_meters
        )
        if exclusive < 0:
            raise ValueError("subset quantities exceed their inclusive parent")
        rate = _scaled(rule.rate_amount, 28, 12)
        amount = Fraction(exclusive * rate, 10**21 * rule.units_per_rate)
        total += amount
        lines.append(
            PricedLine(
                rule.meter_version,
                rule.unit,
                _decimal(exclusive, 9),
                _decimal(rate, 12),
                rule.units_per_rate,
                amount,
            )
        )
    # Fraction.__round__ implements exact ties-to-even, including non-decimal units.
    # Round the whole sum once; never independently round categories.
    rounded = round(total * 10**12)
    if rounded >= 10**28:
        raise ValueError("estimate exceeds NUMERIC(28,12)")
    return UsageEstimate(
        observation.fingerprint(),
        observation.key.digest(),
        binding,
        price.currency,
        tuple(lines),
        _decimal(rounded, 12),
    )
