"""Pure accounting invariants; not SQL serialization, authenticated pricing or grants."""

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, Inexact, localcontext
from typing import Any

import pytest
from sbam_api.financial_reservations.exposure import (
    BudgetSnapshot,
    ExposureError,
    HoldState,
    Reservation,
    admit,
    apply_actual_delta,
    cancel_unclaimed,
    claim,
    exposure_units,
    mark_uncertain,
)
from sbam_api.metering.identity import Attribution

NOW = datetime(2026, 12, 5, tzinfo=UTC)
BUDGET, ACCOUNT, DISPATCH, TENANT, HOLD, CLAIM = (uuid.UUID(int=i) for i in range(501, 507))
HASH = "sha256:" + "a" * 64
BASIS = BudgetSnapshot(
    BUDGET, ACCOUNT, "USD", Decimal("10"), Decimal("2"), Decimal("1"), HASH, 1, True
)
RESERVATION = Reservation(
    HOLD,
    BUDGET,
    ACCOUNT,
    DISPATCH,
    Attribution(TENANT, attempt_id=DISPATCH),
    "USD",
    Decimal("3"),
    HASH,
    HASH,
    HoldState.HELD,
    1,
    NOW,
    NOW,
)


def test_exposure_t01_cap_includes_existing_expense_and_all_holds() -> None:
    admitted = admit(BASIS, RESERVATION, expected_revision=1)
    assert admitted.held == Decimal("4") and admitted.net_expense == Decimal("2")
    assert admitted.revision == 2 and BASIS.held == Decimal("1")
    exact = replace(RESERVATION, amount=Decimal("7"))
    assert not admit(BASIS, exact, expected_revision=1).over_cap
    with pytest.raises(ExposureError, match="exceeds cap"):
        admit(BASIS, replace(exact, amount=Decimal("7.000000000001")), expected_revision=1)


def test_exposure_t02_stale_projection_requires_retry_not_unlocked_admission() -> None:
    first = admit(BASIS, replace(RESERVATION, amount=Decimal("5")), expected_revision=1)
    with pytest.raises(ExposureError, match="stale"):
        admit(first, RESERVATION, expected_revision=1)
    with pytest.raises(ExposureError, match="exceeds cap"):
        admit(first, RESERVATION, expected_revision=2)


@pytest.mark.parametrize(
    "change",
    [
        {"financial_account_id": uuid.UUID(int=601)},
        {"currency": "EUR"},
        {"budget_id": uuid.UUID(int=602)},
        {"policy_sha256": "sha256:" + "b" * 64},
    ],
)
def test_exposure_t03_financial_and_policy_scope_cannot_rebind(change: dict[str, Any]) -> None:
    with pytest.raises(ExposureError):
        admit(BASIS, replace(RESERVATION, **change), expected_revision=1)


def test_exposure_t04_unreconciled_backlog_denies_even_with_apparent_headroom() -> None:
    with pytest.raises(ExposureError, match="backlog"):
        admit(replace(BASIS, reconciled=False), RESERVATION, expected_revision=1)


def test_exposure_t05_claim_uncertain_preserves_amount_forever_without_terminal_proof() -> None:
    claimed = claim(
        RESERVATION, expected_revision=1, claim_id=CLAIM, now=NOW + timedelta(seconds=1)
    )
    uncertain = mark_uncertain(
        claimed, expected_revision=2, claim_id=CLAIM, now=NOW + timedelta(days=400)
    )
    assert uncertain.state is HoldState.UNCERTAIN and uncertain.amount == RESERVATION.amount
    assert (
        uncertain.claim_id == CLAIM
        and uncertain.admission_fingerprint() == RESERVATION.admission_fingerprint()
    )
    for state in (claimed, uncertain):
        with pytest.raises(ExposureError, match="cannot be cancelled"):
            cancel_unclaimed(
                replace(BASIS, held=Decimal("3")),
                state,
                expected_budget_revision=1,
                expected_reservation_revision=state.revision,
                now=NOW + timedelta(days=900),
            )


def test_exposure_t06_only_unclaimed_serialized_cancel_releases_hold_once() -> None:
    budget = admit(BASIS, RESERVATION, expected_revision=1)
    released_budget, released = cancel_unclaimed(
        budget,
        RESERVATION,
        expected_budget_revision=2,
        expected_reservation_revision=1,
        now=NOW + timedelta(seconds=1),
    )
    assert released_budget.held == BASIS.held and released.state is HoldState.RELEASED
    assert released.claim_id is None and released.revision == 2
    with pytest.raises(ExposureError):
        cancel_unclaimed(
            released_budget,
            released,
            expected_budget_revision=3,
            expected_reservation_revision=2,
            now=NOW + timedelta(seconds=2),
        )


def test_exposure_t07_actual_cost_overrun_is_recorded_not_refused_or_forgiven() -> None:
    changed = apply_actual_delta(BASIS, expected_revision=1, signed_delta=Decimal("20"))
    assert changed.over_cap and changed.net_expense == Decimal("22") and changed.held == BASIS.held
    with pytest.raises(ExposureError, match="exceeds cap"):
        admit(changed, RESERVATION, expected_revision=2)
    credited = apply_actual_delta(changed, expected_revision=2, signed_delta=Decimal("-21"))
    assert credited.net_expense == Decimal("1") and credited.held == BASIS.held


def test_exposure_t08_exact_money_arithmetic_ignores_small_decimal_context() -> None:
    source = replace(
        BASIS,
        cap=Decimal("9999999999999999.999999999999"),
        net_expense=Decimal("1234567890123456.123456789012"),
        held=Decimal("0.000000000001"),
    )
    hold = replace(RESERVATION, amount=Decimal("1.000000000001"))
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        changed = admit(source, hold, expected_revision=1)
        assert changed.held == Decimal("1.000000000002")
        changed = apply_actual_delta(
            changed, expected_revision=2, signed_delta=Decimal("-0.000000000001")
        )
        assert changed.net_expense == Decimal("1234567890123456.123456789011")


@pytest.mark.parametrize(
    "amount",
    [
        Decimal("-1"),
        Decimal("NaN"),
        Decimal("Infinity"),
        Decimal("0.0000000000001"),
        Decimal("10000000000000000"),
    ],
)
def test_exposure_t09_invalid_reservation_money_refused(amount: Decimal) -> None:
    with pytest.raises(ValueError):
        replace(RESERVATION, amount=amount)


def test_exposure_t10_same_version_text_does_not_erase_dispatch_or_policy_binding() -> None:
    fingerprint = RESERVATION.admission_fingerprint()
    assert (
        replace(RESERVATION, changed_at=NOW + timedelta(days=1)).admission_fingerprint()
        == fingerprint
    )
    for changed in (
        replace(RESERVATION, amount=Decimal("3.000000000001")),
        replace(RESERVATION, policy_sha256="sha256:" + "b" * 64),
        replace(
            RESERVATION, attribution=replace(RESERVATION.attribution, user_id=uuid.UUID(int=610))
        ),
    ):
        assert changed.admission_fingerprint() != fingerprint
    with pytest.raises(ExposureError, match="dispatch"):
        replace(RESERVATION, dispatch_id=uuid.UUID(int=611))


def test_exposure_t11_platform_is_explicit_not_a_fake_or_wildcard_tenant() -> None:
    platform = replace(
        RESERVATION, attribution=Attribution(None, attempt_id=None), dispatch_id=DISPATCH
    )
    # Existing Attribution correctly excludes all tenant-owned IDs for platform.
    # The separate globally scoped dispatch identity remains mandatory.
    assert admit(BASIS, platform, expected_revision=1).held == Decimal("4")
    assert platform.admission_fingerprint() != RESERVATION.admission_fingerprint()
    with pytest.raises(ValueError):
        Attribution(None, attempt_id=DISPATCH)


def test_exposure_t12_claim_and_cancel_reject_clock_regression_or_wrong_revision() -> None:
    with pytest.raises(ExposureError, match="clock"):
        claim(RESERVATION, expected_revision=1, claim_id=CLAIM, now=NOW - timedelta(microseconds=1))
    with pytest.raises(ExposureError, match="revision"):
        claim(RESERVATION, expected_revision=2, claim_id=CLAIM, now=NOW)
    with pytest.raises(ExposureError, match="clock"):
        cancel_unclaimed(
            replace(BASIS, held=Decimal("3")),
            RESERVATION,
            expected_budget_revision=1,
            expected_reservation_revision=1,
            now=NOW - timedelta(seconds=1),
        )


def test_exposure_t13_projection_bounds_and_undercovered_cancel_fail_closed() -> None:
    with pytest.raises(ExposureError, match="covered"):
        cancel_unclaimed(
            BASIS, RESERVATION, expected_budget_revision=1, expected_reservation_revision=1, now=NOW
        )
    with pytest.raises(ValueError):
        exposure_units(Decimal("1e26"))
    with pytest.raises(ValueError):
        apply_actual_delta(
            replace(BASIS, net_expense=Decimal("99999999999999999999999999.999999999999")),
            expected_revision=1,
            signed_delta=Decimal("0.000000000001"),
        )


@pytest.mark.parametrize("revision", [True, 0, -1, 2**63])
def test_exposure_t14_revision_inputs_are_exact_bounded_integers(revision: int) -> None:
    with pytest.raises(ValueError):
        replace(BASIS, revision=revision)


def test_exposure_t15_partial_actual_expense_does_not_release_unknown_reservation() -> None:
    budget = admit(BASIS, RESERVATION, expected_revision=1)
    claimed = claim(RESERVATION, expected_revision=1, claim_id=CLAIM, now=NOW)
    uncertain = mark_uncertain(claimed, expected_revision=2, claim_id=CLAIM, now=NOW)
    applied = apply_actual_delta(budget, expected_revision=2, signed_delta=Decimal("1.25"))
    assert applied.held == Decimal("4") and applied.net_expense == Decimal("3.25")
    with pytest.raises(ExposureError):
        cancel_unclaimed(
            applied,
            uncertain,
            expected_budget_revision=3,
            expected_reservation_revision=3,
            now=NOW + timedelta(days=10000),
        )


def test_exposure_t16_claim_lineage_and_terminal_state_cannot_be_forged_or_reclaimed() -> None:
    with pytest.raises(ExposureError, match="lineage"):
        replace(RESERVATION, state=HoldState.UNCERTAIN)
    with pytest.raises(ExposureError, match="lineage"):
        replace(RESERVATION, claim_id=CLAIM)
    claimed = claim(RESERVATION, expected_revision=1, claim_id=CLAIM, now=NOW)
    with pytest.raises(ExposureError, match="exact"):
        mark_uncertain(claimed, expected_revision=2, claim_id=uuid.UUID(int=999), now=NOW)
    with pytest.raises(ExposureError, match="unclaimed"):
        claim(claimed, expected_revision=2, claim_id=uuid.UUID(int=999), now=NOW)


@pytest.mark.parametrize("count", [10, 100, 1000, 10000])
def test_exposure_t17_sequential_logical_reservations_never_exceed_cap(count: int) -> None:
    # Logical arithmetic simulation only: no tenant provisioning/SQL/load benchmark.
    budget = replace(BASIS, cap=Decimal(count), net_expense=Decimal(0), held=Decimal(0))
    original = replace(RESERVATION, amount=Decimal(1))
    for _ in range(count):
        budget = admit(budget, original, expected_revision=budget.revision)
    assert budget.held == Decimal(count) and not budget.over_cap
    with pytest.raises(ExposureError, match="cap"):
        admit(budget, original, expected_revision=budget.revision)
