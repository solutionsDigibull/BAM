"""Continuity, exact quantities and physical identity without collectors or external stores."""

import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, localcontext

import pytest
from sbam_api.metering.identity import Attribution, classify_replay
from sbam_api.metering.resource_counters import (
    Continuity,
    ContinuityPolicy,
    CounterSample,
    CounterSeries,
    ResourceInstanceRef,
    ResourceInterval,
    ResourceKind,
    counter_interval,
)
from sbam_contracts.canonical import sha256_of

PRODUCER, CELL, DEPLOYMENT, HOST, BOOT, EPOCH, A, B = (uuid.UUID(int=i) for i in range(1, 9))
RESOURCE = ResourceInstanceRef(CELL, DEPLOYMENT, HOST, BOOT, ResourceKind.CONTAINER, "a" * 64)
SERIES = CounterSeries("cgroup.cpu.usage", "bam.cpu-seconds/v1", "cpu_seconds")
POLICY = ContinuityPolicy("continuity/v1", 3 * 10**9, 10**6)
NOW = datetime(2026, 12, 5, tzinfo=UTC)
START = CounterSample(EPOCH, 2**54, 10**18, NOW, Decimal("10"))
END = CounterSample(
    EPOCH, START.sequence + 1, 10**18 + 10**9, NOW + timedelta(seconds=1), Decimal("12.25")
)


def interval(start: CounterSample = START, end: CounterSample = END) -> ResourceInterval:
    return counter_interval(PRODUCER, RESOURCE, SERIES, start, end, POLICY, Attribution(A))


def test_resource_t01_exact_delta_and_canonical_evidence() -> None:
    result = interval()
    measure = result.observation.measurements[0]
    assert result.continuity is Continuity.COMPLETE
    assert measure.quantity == Decimal("2.25") and measure.quality == "REPORTED"
    assert measure.semantics == "DELTA"
    assert sha256_of(json.loads(result.evidence_bytes)) == result.observation.evidence_sha256
    assert json.loads(result.evidence_bytes)["start"][1] == str(2**54)  # no unsafe JCS integer


def test_resource_t02_decimal_context_cannot_round_usage() -> None:
    start = replace(START, value=Decimal("9999999999999999998.123456789"))
    end = replace(END, value=Decimal("9999999999999999999.987654321"))
    with localcontext() as context:
        context.prec = 2
        assert interval(start, end).observation.measurements[0].quantity == Decimal("1.864197532")


@pytest.mark.parametrize(
    "end,reason",
    [
        (replace(END, reset_epoch=uuid.UUID(int=30)), Continuity.RESET_BOUNDARY),
        (replace(END, value=None, quality="UNKNOWN"), Continuity.MISSING_SAMPLE),
        (replace(END, observed_at=None), Continuity.MISSING_SAMPLE),
        (replace(END, monotonic_ns=None), Continuity.MISSING_SAMPLE),
        (replace(END, sequence=START.sequence), Continuity.OUT_OF_ORDER),
        (replace(END, monotonic_ns=START.monotonic_ns), Continuity.OUT_OF_ORDER),
        (replace(END, sequence=START.sequence + 2), Continuity.GAP),
        (replace(END, monotonic_ns=10**18 + 4 * 10**9), Continuity.GAP),
        (replace(END, observed_at=NOW - timedelta(seconds=1)), Continuity.CLOCK_REGRESSED),
        (replace(END, observed_at=NOW + timedelta(seconds=2)), Continuity.CLOCK_SKEW),
        (replace(END, value=Decimal("1")), Continuity.UNSIGNALLED_RESET),
        (replace(END, quality="INCOMPLETE"), Continuity.INCOMPLETE_SOURCE),
    ],
)
def test_resource_t03_discontinuity_is_unknown_never_zero(
    end: CounterSample, reason: Continuity
) -> None:
    result = interval(end=end)
    assert result.continuity is reason
    assert result.observation.measurements[0].quantity is None
    assert result.observation.measurements[0].quality == "UNKNOWN"


def test_resource_t04_real_zero_and_estimated_are_distinct_from_unknown() -> None:
    assert interval(end=replace(END, value=START.value)).observation.measurements[0].quantity == 0
    assert (
        interval(end=replace(END, quality="ESTIMATED")).observation.measurements[0].quality
        == "ESTIMATED"
    )


def test_resource_t05_original_replay_and_changed_attribution_do_not_fork_identity() -> None:
    original = interval().observation
    assert classify_replay(original, interval().observation) == "REPLAY"
    changed = counter_interval(
        PRODUCER, RESOURCE, SERIES, START, END, POLICY, Attribution(B)
    ).observation
    assert changed.key == original.key and classify_replay(original, changed) == "CONFLICT"


def test_resource_t06_placement_processing_version_or_unit_change_cannot_fork_fact() -> None:
    original = interval().observation
    cases = [
        (replace(RESOURCE, deployment_id=uuid.UUID(int=40)), SERIES, POLICY),
        (replace(RESOURCE, cell_id=uuid.UUID(int=41)), SERIES, POLICY),
        (RESOURCE, replace(SERIES, meter_version="bam.cpu-seconds/v2"), POLICY),
        (RESOURCE, replace(SERIES, unit="different-unit"), POLICY),
        (RESOURCE, SERIES, replace(POLICY, version="continuity/v2")),
    ]
    for resource, series, policy in cases:
        changed = counter_interval(
            PRODUCER, resource, series, START, END, policy, Attribution(A)
        ).observation
        assert changed.key == original.key and classify_replay(original, changed) == "CONFLICT"


def test_resource_t07_actual_boot_runtime_reset_or_series_changes_identity() -> None:
    original = interval().observation
    changed_boot = replace(RESOURCE, host_boot_id=uuid.UUID(int=42))
    changed_id = replace(RESOURCE, instance_id="b" * 64)
    for resource in (changed_boot, changed_id):
        assert (
            counter_interval(
                PRODUCER, resource, SERIES, START, END, POLICY, Attribution(A)
            ).observation.key
            != original.key
        )
    assert (
        counter_interval(
            PRODUCER,
            RESOURCE,
            replace(SERIES, name="cgroup.network.rx"),
            START,
            END,
            POLICY,
            Attribution(A),
        ).observation.key
        != original.key
    )


@pytest.mark.parametrize(
    "kind,identifier,generation",
    [
        (ResourceKind.CONTAINER, "a" * 12, None),
        (ResourceKind.CGROUP, "/sys/fs/cgroup/job", uuid.UUID(int=90)),
        (ResourceKind.CGROUP, "0", uuid.UUID(int=90)),
        (ResourceKind.CGROUP, "12", None),
        (ResourceKind.VM, "friendly-vm-name", uuid.UUID(int=90)),
        (ResourceKind.VM, str(uuid.UUID(int=90)), None),
        (ResourceKind.HOST, "friendly-host-name", None),
    ],
)
def test_resource_t08_noncanonical_identity_or_missing_generation_refuses(
    kind: ResourceKind, identifier: str, generation: uuid.UUID | None
) -> None:
    with pytest.raises(ValueError):
        ResourceInstanceRef(CELL, DEPLOYMENT, HOST, BOOT, kind, identifier, generation)


@pytest.mark.parametrize(
    "value", [Decimal("-1"), Decimal("NaN"), Decimal("Infinity"), Decimal("1e-10"), Decimal("1e19")]
)
def test_resource_t09_nonfinite_negative_or_unrepresentable_quantity_refuses(
    value: Decimal,
) -> None:
    with pytest.raises(ValueError):
        replace(START, value=value)


def test_resource_t10_vm_and_cgroup_generations_are_not_reused() -> None:
    for kind, identifier in (
        (ResourceKind.VM, str(uuid.UUID(int=50))),
        (ResourceKind.CGROUP, "15"),
    ):
        first = ResourceInstanceRef(
            CELL, DEPLOYMENT, HOST, BOOT, kind, identifier, uuid.UUID(int=70)
        )
        assert first.digest() != replace(first, instance_generation=uuid.UUID(int=71)).digest()


def test_resource_t11_history_delay_has_no_new_delivery_clock_identity() -> None:
    result = interval()
    assert result.observation.source_observed_at == END.observed_at
    assert classify_replay(result.observation, interval().observation) == "REPLAY"
    assert result.observation.key.revision == 0


@pytest.mark.parametrize(
    "changes",
    [
        {"sequence": True},
        {"sequence": -1},
        {"monotonic_ns": True},
        {"monotonic_ns": -1},
        {"observed_at": datetime(2026, 12, 5)},
        {"value": None},
        {"quality": "UNKNOWN"},
    ],
)
def test_resource_t12_malformed_source_samples_refuse(changes: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        replace(START, **changes)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "changes",
    [
        {"max_gap_ns": True},
        {"max_gap_ns": 0},
        {"max_gap_ns": 86400 * 10**9 + 1},
        {"max_wall_skew_ns": -1},
        {"max_wall_skew_ns": 4 * 10**9},
    ],
)
def test_resource_t13_continuity_policy_must_be_explicit_and_bounded(
    changes: dict[str, object],
) -> None:
    with pytest.raises(ValueError):
        replace(POLICY, **changes)  # type: ignore[arg-type]


def test_resource_t14_vm_host_movement_cannot_fork_existing_physical_fact() -> None:
    original = ResourceInstanceRef(
        CELL, DEPLOYMENT, HOST, BOOT, ResourceKind.VM, str(uuid.UUID(int=60)), uuid.UUID(int=61)
    )
    moved = replace(original, host_id=uuid.UUID(int=62), host_boot_id=uuid.UUID(int=63))
    first = counter_interval(PRODUCER, original, SERIES, START, END, POLICY, Attribution(A))
    second = counter_interval(PRODUCER, moved, SERIES, START, END, POLICY, Attribution(A))
    assert first.observation.key == second.observation.key
    assert classify_replay(first.observation, second.observation) == "CONFLICT"
