"""Physical measurement identity and replay checks, independent of tenant placement.

These are internal immutable values, not wire models or an authenticated producer registry.
The future ingestion repository must arbitrate identities atomically in PostgreSQL.
"""

import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from sbam_contracts.canonical import HASH_PATTERN, sha256_of

Quality = Literal["REPORTED", "ESTIMATED", "INCOMPLETE", "UNKNOWN"]
Semantics = Literal["DELTA", "CUMULATIVE", "GAUGE"]


def _identifier(value: str, limit: int) -> None:
    if not isinstance(value, str) or not value or len(value) > limit or value != value.strip():
        raise ValueError("identifier must be a nonempty exact string without edge whitespace")
    try:
        encoded = value.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("identifier must be valid UTF-8") from exc
    if len(encoded) > limit or any(unicodedata.category(c) == "Cc" for c in value):
        raise ValueError("identifier exceeds its byte bound or contains control characters")


def _uuid(value: uuid.UUID) -> None:
    if not isinstance(value, uuid.UUID) or value.int == 0:
        raise ValueError("identity must be a nonzero UUID")


def _quantity(value: Decimal) -> str:
    """Exact NUMERIC(28,9) text, without Decimal.normalize/context rounding or float conversion."""
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise ValueError("quantity must be a finite nonnegative Decimal")
    if value == 0:
        return "0"
    parts = value.as_tuple()
    exponent = parts.exponent
    if not isinstance(exponent, int):
        raise ValueError("quantity exponent must be finite")
    # Strip coefficient trailing zeros for scale validation, without expanding a huge exponent.
    zeros = 0
    for digit in reversed(parts.digits):
        if digit != 0:
            break
        zeros += 1
    if max(0, len(parts.digits) + exponent) > 19 or max(0, -exponent - zeros) > 9:
        raise ValueError("quantity cannot be represented exactly as NUMERIC(28,9)")
    compact = Decimal((parts.sign, parts.digits[: len(parts.digits) - zeros], exponent + zeros))
    return format(compact, "f")


@dataclass(frozen=True, slots=True)
class PhysicalEventKey:
    producer_id: uuid.UUID
    source_generation: str
    external_event_key: str = field(repr=False)
    revision: int = 0

    def __post_init__(self) -> None:
        _uuid(self.producer_id)
        _identifier(self.source_generation, 128)
        _identifier(self.external_event_key, 512)
        if type(self.revision) is not int or not 0 <= self.revision <= 2**31 - 1:
            raise ValueError("revision must be an integer in the source revision range")

    def digest(self) -> str:
        """Tenant, deployment restart and delivery/receipt IDs never participate in identity."""
        return sha256_of(
            [
                "bam.physical-event/v1",
                str(self.producer_id),
                self.source_generation,
                self.external_event_key,
                self.revision,
            ]
        )


@dataclass(frozen=True, slots=True)
class Attribution:
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    attempt_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        children = (self.project_id, self.user_id, self.run_id, self.attempt_id)
        if self.tenant_id is None and any(value is not None for value in children):
            raise ValueError("platform attribution cannot contain tenant-owned references")
        for value in (self.tenant_id, *children):
            if value is not None:
                _uuid(value)


def attribution_scope(attribution: Attribution) -> list[str | None]:
    """The 5-field attribution tuple, stringified for a canonical/fingerprint payload."""
    return [
        str(value) if value is not None else None
        for value in (
            attribution.tenant_id,
            attribution.project_id,
            attribution.user_id,
            attribution.run_id,
            attribution.attempt_id,
        )
    ]


@dataclass(frozen=True, slots=True)
class Measurement:
    meter_version: str
    unit: str
    quantity: Decimal | None
    quality: Quality = "REPORTED"
    semantics: Semantics = "DELTA"

    def __post_init__(self) -> None:
        _identifier(self.meter_version, 160)
        _identifier(self.unit, 64)
        if self.quality not in ("REPORTED", "ESTIMATED", "INCOMPLETE", "UNKNOWN"):
            raise ValueError("unrecognized measurement quality")
        if self.semantics not in ("DELTA", "CUMULATIVE", "GAUGE"):
            raise ValueError("unrecognized measurement semantics")
        if self.quantity is None:
            if self.quality not in ("INCOMPLETE", "UNKNOWN"):
                raise ValueError("a missing quantity must remain incomplete or unknown")
        else:
            _quantity(self.quantity)
            if self.quality == "UNKNOWN":
                raise ValueError("unknown quantity must not be substituted with a number")


@dataclass(frozen=True, slots=True)
class Observation:
    key: PhysicalEventKey
    attribution: Attribution
    measurements: tuple[Measurement, ...]
    source_observed_at: datetime | None = None
    evidence_sha256: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.key, PhysicalEventKey) or not isinstance(
            self.attribution, Attribution
        ):
            raise ValueError("observation requires a physical key and explicit attribution")
        if not isinstance(self.measurements, tuple) or not 1 <= len(self.measurements) <= 64:
            raise ValueError("observation requires an immutable tuple of 1 to 64 measurements")
        if any(not isinstance(m, Measurement) for m in self.measurements):
            raise ValueError("all observation measurements must be validated values")
        names = [m.meter_version for m in self.measurements]
        if len(set(names)) != len(names):
            raise ValueError("each versioned meter may appear only once per observation")
        if self.source_observed_at is not None:
            if (
                not isinstance(self.source_observed_at, datetime)
                or self.source_observed_at.utcoffset() is None
            ):
                raise ValueError("source timestamp must identify an aware instant")
            object.__setattr__(self, "source_observed_at", self.source_observed_at.astimezone(UTC))
        if self.evidence_sha256 is not None and (
            not isinstance(self.evidence_sha256, str)
            or HASH_PATTERN.fullmatch(self.evidence_sha256) is None
        ):
            raise ValueError("evidence hash must use the canonical sha256 format")

    def canonical_payload(self) -> dict[str, Any]:
        """Fresh canonical fact document; receipt/delivery metadata is deliberately absent."""
        scope = self.attribution
        instant = self.source_observed_at
        return {
            "schema": "bam.physical-observation/v1",
            "key": self.key.digest(),
            "attribution": attribution_scope(scope),
            "source_observed_at": (
                instant.astimezone(UTC).isoformat(timespec="microseconds")
                if instant is not None
                else None
            ),
            "evidence_sha256": self.evidence_sha256,
            "measurements": [
                [
                    m.meter_version,
                    m.unit,
                    _quantity(m.quantity) if m.quantity is not None else None,
                    m.quality,
                    m.semantics,
                ]
                for m in sorted(self.measurements, key=lambda measure: measure.meter_version)
            ],
        }

    def fingerprint(self) -> str:
        return sha256_of(self.canonical_payload())


def classify_replay(existing: Observation, incoming: Observation) -> Literal["REPLAY", "CONFLICT"]:
    """Same physical event with changed attribution/content must quarantine, never post twice.

    This does not authenticate the source, persist a conflict or arbitrate concurrent inserts.
    Different source revisions are different facts, not permission to charge twice.
    """
    if existing.key != incoming.key:
        raise ValueError("replay comparison requires the same physical event identity")
    return "REPLAY" if existing.fingerprint() == incoming.fingerprint() else "CONFLICT"
