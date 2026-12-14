"""Metering source identity semantics; no database/provider or adapter activation."""

import uuid
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal, localcontext

import pytest
from hypothesis import given
from hypothesis import strategies as st
from sbam_api.metering.identity import (
    Attribution,
    Measurement,
    Observation,
    PhysicalEventKey,
    classify_replay,
)

PRODUCER = uuid.UUID("10000000-0000-0000-0000-000000000001")
TENANT = uuid.UUID("20000000-0000-0000-0000-000000000001")
OTHER = uuid.UUID("20000000-0000-0000-0000-000000000002")
ATTEMPT = uuid.UUID("30000000-0000-0000-0000-000000000001")
KEY = PhysicalEventKey(PRODUCER, "provider-account-lifetime", "request/7")
USAGE = Measurement("tokens.input/v1", "token", Decimal("1000"))
WHEN = datetime(2026, 12, 4, 0, 0, 0, 123456, tzinfo=UTC)
FACT = Observation(KEY, Attribution(TENANT, attempt_id=ATTEMPT), (USAGE,), WHEN)


def test_meter_id_t01_callback_wrapper_and_restore_replay() -> None:
    callback = Observation(
        PhysicalEventKey(PRODUCER, "provider-account-lifetime", "request/7"),
        Attribution(TENANT, attempt_id=ATTEMPT),
        (replace(USAGE, quantity=Decimal("1000.0000000000")),),
        WHEN,
    )
    assert FACT.key.digest() == callback.key.digest()
    assert classify_replay(FACT, callback) == "REPLAY"


@pytest.mark.parametrize(
    "scope", [Attribution(OTHER, attempt_id=ATTEMPT), Attribution(None), Attribution(TENANT)]
)
def test_meter_id_t02_changed_attribution_is_same_identity_conflict(scope: Attribution) -> None:
    changed = replace(FACT, attribution=scope)
    assert changed.key.digest() == FACT.key.digest()
    assert classify_replay(FACT, changed) == "CONFLICT"


@pytest.mark.parametrize(
    "measurement",
    [
        replace(USAGE, quantity=Decimal("1001")),
        replace(USAGE, unit="byte"),
        replace(USAGE, quality="ESTIMATED"),
        replace(USAGE, semantics="CUMULATIVE"),
        replace(USAGE, meter_version="tokens.input/v2"),
    ],
)
def test_meter_id_t03_changed_measurement_conflicts(measurement: Measurement) -> None:
    assert classify_replay(FACT, replace(FACT, measurements=(measurement,))) == "CONFLICT"


def test_meter_id_t04_missing_quantity_is_not_zero() -> None:
    unknown = replace(USAGE, quantity=None, quality="UNKNOWN")
    zero = replace(USAGE, quantity=Decimal(0))
    assert (
        classify_replay(replace(FACT, measurements=(unknown,)), replace(FACT, measurements=(zero,)))
        == "CONFLICT"
    )
    with pytest.raises(ValueError, match="unknown quantity"):
        replace(unknown, quantity=Decimal(0))
    with pytest.raises(ValueError, match="missing quantity"):
        replace(zero, quantity=None)


def test_meter_id_t05_source_timestamp_normalizes_instant_and_preserves_precision() -> None:
    same = WHEN.astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert classify_replay(FACT, replace(FACT, source_observed_at=same)) == "REPLAY"
    later = replace(FACT, source_observed_at=WHEN + timedelta(microseconds=1))
    assert classify_replay(FACT, later) == "CONFLICT"
    with pytest.raises(ValueError, match="aware instant"):
        replace(FACT, source_observed_at=WHEN.replace(tzinfo=None))


def test_meter_id_t06_evidence_changed_or_missing_conflicts() -> None:
    proof = replace(FACT, evidence_sha256="sha256:" + "a" * 64)
    assert classify_replay(proof, FACT) == "CONFLICT"
    assert (
        classify_replay(proof, replace(proof, evidence_sha256="sha256:" + "b" * 64)) == "CONFLICT"
    )
    with pytest.raises(ValueError, match="evidence hash"):
        replace(FACT, evidence_sha256="a" * 64)


def test_meter_id_t07_measurement_order_not_identity_or_fingerprint() -> None:
    output = Measurement("tokens.output/v1", "token", Decimal(2))
    first = replace(FACT, measurements=(USAGE, output))
    second = replace(first, measurements=(output, USAGE))
    assert classify_replay(first, second) == "REPLAY"
    with pytest.raises(ValueError, match="only once"):
        replace(first, measurements=(USAGE, USAGE))


@pytest.mark.parametrize(
    "key",
    [
        replace(KEY, producer_id=OTHER),
        replace(KEY, source_generation="reset-2"),
        replace(KEY, external_event_key="request/8"),
        replace(KEY, revision=1),
    ],
)
def test_meter_id_t08_source_namespace_generation_and_revision_are_distinct(
    key: PhysicalEventKey,
) -> None:
    other = replace(FACT, key=key)
    assert FACT.key.digest() != other.key.digest()
    with pytest.raises(ValueError, match="same physical event"):
        classify_replay(FACT, other)


@pytest.mark.parametrize("revision", [-1, 2**31, True, "1", None])
def test_meter_id_t09_revision_validation(revision: object) -> None:
    with pytest.raises(ValueError, match="revision"):
        PhysicalEventKey(PRODUCER, "generation", "event", revision)  # type: ignore[arg-type]


@pytest.mark.parametrize("key", ["", " id", "id ", "id\nline", "\x00", "\ud800", "é" * 257])
def test_meter_id_t10_exact_opaque_key_validation(key: str) -> None:
    with pytest.raises(ValueError):
        replace(KEY, external_event_key=key)


def test_meter_id_t11_opaque_keys_are_not_silently_normalized_or_leaked_by_repr() -> None:
    first = replace(KEY, external_event_key="é")
    second = replace(KEY, external_event_key="e\u0301")
    assert first.digest() != second.digest()
    assert KEY.external_event_key not in repr(KEY)
    with pytest.raises(ValueError):
        replace(KEY, source_generation="é" * 65)
    with pytest.raises(ValueError):
        replace(KEY, producer_id=uuid.UUID(int=0))


@pytest.mark.parametrize(
    "number",
    ["NaN", "sNaN", "Infinity", "-Infinity", "-1", "1e19", "1e-10", "1e1000000", "1e-1000000"],
)
def test_meter_id_t12_quantities_refuse_loss_or_unbounded_expansion(number: str) -> None:
    with pytest.raises(ValueError):
        replace(USAGE, quantity=Decimal(number))


def test_meter_id_t13_decimal_context_cannot_round_fingerprint() -> None:
    precise = replace(
        FACT, measurements=(replace(USAGE, quantity=Decimal("1234567890123456789.123456789")),)
    )
    expected = precise.fingerprint()
    with localcontext() as context:
        context.prec = 2
        assert precise.fingerprint() == expected
    zero = replace(FACT, measurements=(replace(USAGE, quantity=Decimal("-0E+1000000")),))
    assert (
        zero.fingerprint()
        == replace(FACT, measurements=(replace(USAGE, quantity=Decimal(0)),)).fingerprint()
    )
    with pytest.raises(ValueError):
        replace(USAGE, quantity=0.1)  # type: ignore[arg-type]


@given(st.integers(min_value=0, max_value=10**19 - 1), st.integers(min_value=0, max_value=12))
def test_meter_id_t14_equivalent_decimal_scales_replay(amount: int, zeros: int) -> None:
    original = replace(FACT, measurements=(replace(USAGE, quantity=Decimal(amount)),))
    scaled = Decimal(str(amount) + "." + "0" * zeros) if zeros else Decimal(amount)
    assert (
        classify_replay(
            original, replace(original, measurements=(replace(USAGE, quantity=scaled),))
        )
        == "REPLAY"
    )


def test_meter_id_t15_internal_values_are_immutable_and_platform_explicit() -> None:
    with pytest.raises(FrozenInstanceError):
        KEY.revision = 1  # type: ignore[misc]
    with pytest.raises(ValueError, match="platform attribution"):
        Attribution(None, user_id=OTHER)
    with pytest.raises(ValueError, match="immutable tuple"):
        replace(FACT, measurements=[USAGE])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="immutable tuple"):
        replace(FACT, measurements=())
    assert Observation(KEY, Attribution(None), (USAGE,)).fingerprint()


def test_meter_id_t16_v1_golden_vectors() -> None:
    assert KEY.digest() == "sha256:2230307461b64e5e0781ae4c7a511ccb3b717ffd6f28bbc701ef2dd391d51381"
    assert (
        FACT.fingerprint()
        == "sha256:23ff1ba11722727294cc23a12ecb941dd781eb1c51b6f80502c1da1c9b488ebe"
    )
