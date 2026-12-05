"""Deterministic resource-counter facts, not collectors, authorization or billing.

Reuse existing metering values/identity arbitration. Placement/delivery changes never
fork a physical source event; invalid continuity preserves UNKNOWN rather than zero.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from sbam_contracts.canonical import canonical_json, sha256_of

from sbam_api.metering.identity import (
    Attribution,
    Measurement,
    Observation,
    PhysicalEventKey,
    Quality,
    _identifier,
    _quantity,
    _uuid,
)


class ResourceKind(StrEnum):
    HOST = "HOST"
    CONTAINER = "CONTAINER"
    CGROUP = "CGROUP"
    VM = "VM"


@dataclass(frozen=True, slots=True)
class ResourceInstanceRef:
    cell_id: uuid.UUID
    deployment_id: uuid.UUID
    host_id: uuid.UUID
    host_boot_id: uuid.UUID
    kind: ResourceKind
    instance_id: str
    instance_generation: uuid.UUID | None = None

    def __post_init__(self) -> None:
        for value in (self.cell_id, self.deployment_id, self.host_id, self.host_boot_id):
            _uuid(value)
        if not isinstance(self.kind, ResourceKind):
            raise ValueError("explicit physical resource kind required")
        _identifier(self.instance_id, 160)
        if self.kind is ResourceKind.CONTAINER:
            if (
                re.fullmatch(r"[a-f0-9]{64}", self.instance_id) is None
                or self.instance_generation is not None
            ):
                raise ValueError("full container ID required; names and short IDs are reusable")
        elif self.kind is ResourceKind.HOST:
            if self.instance_id != str(self.host_id) or self.instance_generation is not None:
                raise ValueError("host identity and boot ID define the host incarnation")
        else:
            if self.instance_generation is None:
                raise ValueError("VM/cgroup generation required; paths/names alone are reusable")
            _uuid(self.instance_generation)
            if self.kind is ResourceKind.VM:
                value = uuid.UUID(self.instance_id)
                _uuid(value)
                if self.instance_id != str(value):
                    raise ValueError("canonical enrolled VM instance UUID required")
            elif (
                re.fullmatch(r"[1-9][0-9]{0,19}", self.instance_id) is None
                or int(self.instance_id) >= 2**64
            ):
                raise ValueError("canonical positive kernel cgroup identifier required")

    def physical_key(self) -> list[str | None]:
        return [
            "bam.resource-instance/v1",
            self.kind.value,
            str(self.host_id) if self.kind is not ResourceKind.VM else None,
            str(self.host_boot_id) if self.kind is not ResourceKind.VM else None,
            self.instance_id,
            str(self.instance_generation) if self.instance_generation else None,
        ]

    def digest(self) -> str:
        # Cell/deployment and VM host placement cannot fork an existing resource fact.
        # Actual counter-owner changes need reset lineage, never a delivery/agent epoch.
        return sha256_of(self.physical_key())


@dataclass(frozen=True, slots=True)
class CounterSeries:
    name: str  # stable source counter name; independent of processing/pricing versions
    meter_version: str
    unit: str  # samples already in this exact normalized unit; no implicit conversion

    def __post_init__(self) -> None:
        _identifier(self.name, 128)
        _identifier(self.meter_version, 160)
        _identifier(self.unit, 64)


@dataclass(frozen=True, slots=True)
class CounterSample:
    reset_epoch: uuid.UUID
    sequence: int
    monotonic_ns: int | None
    observed_at: datetime | None
    value: Decimal | None
    quality: Quality = "REPORTED"

    def __post_init__(self) -> None:
        _uuid(self.reset_epoch)
        if type(self.sequence) is not int or not 0 <= self.sequence < 2**63:
            raise ValueError("source sample sequence must be a bounded integer")
        if self.monotonic_ns is not None and (
            type(self.monotonic_ns) is not int or not 0 <= self.monotonic_ns < 2**64
        ):
            raise ValueError("monotonic source clock must be an unsigned bounded integer")
        if self.observed_at is not None:
            if not isinstance(self.observed_at, datetime) or self.observed_at.utcoffset() is None:
                raise ValueError("source clock must be aware or explicitly absent")
            object.__setattr__(self, "observed_at", self.observed_at.astimezone(UTC))
        Measurement(
            "bam.resource-counter-input/v1", "source_unit", self.value, self.quality, "CUMULATIVE"
        )

    def evidence(self) -> list[str | None]:
        return [
            str(self.reset_epoch),
            str(self.sequence),
            str(self.monotonic_ns) if self.monotonic_ns is not None else None,
            self.observed_at.isoformat(timespec="microseconds") if self.observed_at else None,
            _quantity(self.value) if self.value is not None else None,
            self.quality,
        ]


@dataclass(frozen=True, slots=True)
class ContinuityPolicy:
    version: str
    max_gap_ns: int
    max_wall_skew_ns: int

    def __post_init__(self) -> None:
        _identifier(self.version, 160)
        if type(self.max_gap_ns) is not int or not 1 <= self.max_gap_ns <= 86400 * 10**9:
            raise ValueError("explicit bounded maximum sample gap required")
        if (
            type(self.max_wall_skew_ns) is not int
            or not 0 <= self.max_wall_skew_ns <= self.max_gap_ns
        ):
            raise ValueError("explicit bounded source clock skew required")


class Continuity(StrEnum):
    COMPLETE = "COMPLETE"
    RESET_BOUNDARY = "RESET_BOUNDARY"
    MISSING_SAMPLE = "MISSING_SAMPLE"
    OUT_OF_ORDER = "OUT_OF_ORDER"
    GAP = "GAP"
    CLOCK_REGRESSED = "CLOCK_REGRESSED"
    CLOCK_SKEW = "CLOCK_SKEW"
    UNSIGNALLED_RESET = "UNSIGNALLED_RESET"
    INCOMPLETE_SOURCE = "INCOMPLETE_SOURCE"


@dataclass(frozen=True, slots=True)
class ResourceInterval:
    observation: Observation
    continuity: Continuity
    evidence_bytes: bytes  # canonical immutable document; hash is not evidence custody


def _units(value: Decimal) -> int:
    whole, _, fraction = _quantity(value).partition(".")
    return int(whole) * 10**9 + int(fraction.ljust(9, "0"))


def counter_interval(
    producer_id: uuid.UUID,
    resource: ResourceInstanceRef,
    series: CounterSeries,
    start: CounterSample,
    end: CounterSample,
    policy: ContinuityPolicy,
    attribution: Attribution,
    *,
    revision: int = 0,
) -> ResourceInterval:
    """Interpret one pair, retain unknowns, never sum overlapping resource hierarchies.

    Registry enrollment/immutable attribution and evidence retention remain repository/
    collector responsibilities. Retries/restores must reuse original identities/samples.
    """
    if not (
        isinstance(resource, ResourceInstanceRef)
        and isinstance(series, CounterSeries)
        and isinstance(start, CounterSample)
        and isinstance(end, CounterSample)
        and isinstance(policy, ContinuityPolicy)
        and isinstance(attribution, Attribution)
    ):
        raise ValueError("validated source identity, samples, continuity and attribution required")
    key = PhysicalEventKey(
        producer_id,
        resource.digest(),
        sha256_of(
            [
                "bam.resource-counter-interval/v1",
                series.name,
                str(start.reset_epoch),
                str(start.sequence),
                str(end.reset_epoch),
                str(end.sequence),
            ]
        ),
        revision,
    )
    state = Continuity.COMPLETE
    if start.reset_epoch != end.reset_epoch:
        state = Continuity.RESET_BOUNDARY
    elif any(
        value is None
        for value in (
            start.monotonic_ns,
            end.monotonic_ns,
            start.observed_at,
            end.observed_at,
            start.value,
            end.value,
        )
    ):
        state = Continuity.MISSING_SAMPLE
    elif (
        start.monotonic_ns is not None
        and end.monotonic_ns is not None
        and start.observed_at is not None
        and end.observed_at is not None
        and start.value is not None
        and end.value is not None
    ):
        gap = end.monotonic_ns - start.monotonic_ns
        wall = end.observed_at - start.observed_at
        wall_ns = (wall.days * 86400 + wall.seconds) * 10**9 + wall.microseconds * 1000
        if end.sequence <= start.sequence or gap <= 0:
            state = Continuity.OUT_OF_ORDER
        elif end.sequence != start.sequence + 1 or gap > policy.max_gap_ns:
            state = Continuity.GAP
        elif wall_ns < 0:
            state = Continuity.CLOCK_REGRESSED
        elif abs(wall_ns - gap) > policy.max_wall_skew_ns:
            state = Continuity.CLOCK_SKEW
        elif end.value < start.value:
            state = Continuity.UNSIGNALLED_RESET
        elif start.quality in ("INCOMPLETE", "UNKNOWN") or end.quality in ("INCOMPLETE", "UNKNOWN"):
            state = Continuity.INCOMPLETE_SOURCE
    quantity: Decimal | None = None
    quality: Quality = "UNKNOWN"
    if state is Continuity.COMPLETE and start.value is not None and end.value is not None:
        delta = _units(end.value) - _units(start.value)
        quantity = Decimal((0, tuple(int(digit) for digit in str(delta)), -9))
        quality = "ESTIMATED" if "ESTIMATED" in (start.quality, end.quality) else "REPORTED"
    evidence = {
        "schema": "bam.resource-counter-evidence/v1",
        "resource": resource.physical_key(),
        "placement": [
            str(resource.cell_id),
            str(resource.deployment_id),
            str(resource.host_id),
            str(resource.host_boot_id),
        ],
        "series": [series.name, series.meter_version, series.unit],
        "start": start.evidence(),
        "end": end.evidence(),
        "continuity": state.value,
        "policy": [policy.version, str(policy.max_gap_ns), str(policy.max_wall_skew_ns)],
    }
    observation = Observation(
        key,
        attribution,
        (Measurement(series.meter_version, series.unit, quantity, quality, "DELTA"),),
        end.observed_at,
        sha256_of(evidence),
    )
    return ResourceInterval(observation, state, canonical_json(evidence))
