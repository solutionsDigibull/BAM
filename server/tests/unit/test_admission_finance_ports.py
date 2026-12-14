"""Synthetic verifier results exercise deterministic guards, never real provider trust."""

import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, Inexact, localcontext
from typing import Any

import pytest
from sbam_api.accounting.expenses import ExpenseKind, ExpenseStatement
from sbam_api.financial_reservations.exposure import (
    BudgetSnapshot,
    ExposureError,
    HoldState,
    Reservation,
)
from sbam_api.llm_admission.finance_ports import (
    AttemptClosure,
    Attestation,
    BoundCertificate,
    Capability,
    DispatchRequest,
    InvocationAttempt,
    InvocationReconciliation,
    MeterCeiling,
    RetainedEffect,
    TerminalCertificate,
    TerminalRequest,
    TerminalStatus,
    VerifierEnrollment,
    admission_bound,
    plan_resolution,
)
from sbam_api.metering.identity import Attribution
from sbam_api.metering.pricing import DispatchPriceBinding, PriceRule, PriceVersion

NOW = datetime(2026, 12, 5, tzinfo=UTC)
ACCOUNT, AUTHORITY, INVOCATION, ATTEMPT, TENANT, PROJECT, BUDGET, HOLD, CLAIM = (
    uuid.UUID(int=i) for i in range(1101, 1110)
)
H = "sha256:" + "a" * 64
PRICE = PriceVersion(
    uuid.UUID(int=1110),
    ACCOUNT,
    "fixture-model",
    "USD",
    NOW - timedelta(days=1),
    NOW + timedelta(days=1),
    H,
    (
        PriceRule("input/v1", "TOKEN", Decimal("0.01"), ("cached/v1",), 1000),
        PriceRule("cached/v1", "TOKEN", Decimal("0.001"), (), 1000),
        PriceRule("output/v1", "TOKEN", Decimal("0.02"), (), 1000),
    ),
)
REQUEST = DispatchRequest(
    INVOCATION,
    ATTEMPT,
    H,
    1,
    Attribution(TENANT, PROJECT, attempt_id=ATTEMPT),
    DispatchPriceBinding(PRICE.id, PRICE.fingerprint(), ACCOUNT, PRICE.model, NOW),
)
ENROLLMENT = VerifierEnrollment(
    AUTHORITY,
    ACCOUNT,
    1,
    "key/v1",
    frozenset(Capability),
    NOW - timedelta(days=1),
    NOW + timedelta(days=1),
)


def attestation(fingerprint: str) -> Attestation:
    return Attestation(AUTHORITY, 1, "key/v1", fingerprint, H, NOW, NOW + timedelta(seconds=30))


BOUND = BoundCertificate(
    attestation(REQUEST.fingerprint()),
    (
        MeterCeiling("input/v1", "TOKEN", Decimal(100)),
        MeterCeiling("cached/v1", "TOKEN", Decimal(100)),
        MeterCeiling("output/v1", "TOKEN", Decimal(50)),
    ),
    2,
    Decimal("0.001"),
)
RESERVATION = Reservation(
    HOLD,
    BUDGET,
    ACCOUNT,
    ATTEMPT,
    REQUEST.attribution,
    "USD",
    Decimal(3),
    PRICE.fingerprint(),
    H,
    HoldState.CLAIMED,
    2,
    NOW,
    NOW,
    CLAIM,
)
SNAPSHOT = BudgetSnapshot(BUDGET, ACCOUNT, "USD", Decimal(10), Decimal(7), Decimal(4), H, 3, True)
STATEMENT = ExpenseStatement(
    ACCOUNT,
    "provider/v1",
    "economic-1",
    0,
    uuid.UUID(int=1111),
    REQUEST.attribution,
    "USD",
    Decimal(2),
    "REPORT",
    H,
    0,
)
EFFECT = RetainedEffect(uuid.UUID(int=1112), STATEMENT)
CENSUS = InvocationReconciliation(
    INVOCATION,
    (InvocationAttempt(ATTEMPT, 1, 3, H, AttemptClosure.VERIFIED_FINAL, HOLD, 2, CLAIM, H),),
    1,
)
TERMINAL = TerminalRequest(REQUEST, RESERVATION, (EFFECT,), H, CENSUS)
CERTIFICATE = TerminalCertificate(
    attestation(TERMINAL.fingerprint()), TerminalStatus.FINALIZED, Decimal(2)
)


def test_finance01_bound_is_conservative_with_subsets_fees_and_retries() -> None:
    # (100*.01/1000 +100*.001/1000 +50*.02/1000 +.001)*2
    assert admission_bound(REQUEST, PRICE, BOUND, ENROLLMENT, now=NOW) == Decimal("0.0062")
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        assert admission_bound(REQUEST, PRICE, BOUND, ENROLLMENT, now=NOW) == Decimal("0.0062")


def test_finance02_fractional_smallest_currency_unit_rounds_up_not_to_zero() -> None:
    price = replace(PRICE, rules=(PriceRule("x", "TOKEN", Decimal("0.000000000001"), (), 3),))
    request = replace(REQUEST, price=replace(REQUEST.price, price_fingerprint=price.fingerprint()))
    certificate = BoundCertificate(
        attestation(request.fingerprint()), (MeterCeiling("x", "TOKEN", Decimal(1)),), 1, Decimal(0)
    )
    assert admission_bound(request, price, certificate, ENROLLMENT, now=NOW) == Decimal(
        "0.000000000001"
    )


@pytest.mark.parametrize(
    "change",
    [
        {"meters": BOUND.meters[:2]},
        {"meters": (replace(BOUND.meters[0], unit="BYTE"), *BOUND.meters[1:])},
        {"attestation": replace(BOUND.attestation, request_fingerprint="sha256:" + "b" * 64)},
        {"attestation": replace(BOUND.attestation, authority_id=uuid.UUID(int=1199))},
        {"attestation": replace(BOUND.attestation, enrollment_generation=2)},
        {"attestation": replace(BOUND.attestation, key_version="other-key")},
    ],
)
def test_finance03_changed_meter_or_authority_binding_refuses(change: dict[str, Any]) -> None:
    with pytest.raises(ExposureError):
        admission_bound(REQUEST, PRICE, replace(BOUND, **change), ENROLLMENT, now=NOW)


@pytest.mark.parametrize("elapsed", [-1, 30, 31, 86400])
def test_finance04_freshness_is_half_open_and_future_proofs_refuse(elapsed: int) -> None:
    with pytest.raises(ExposureError):
        admission_bound(REQUEST, PRICE, BOUND, ENROLLMENT, now=NOW + timedelta(seconds=elapsed))


@pytest.mark.parametrize(
    "change",
    [
        {"capabilities": frozenset({Capability.TERMINAL})},
        {"financial_account_id": uuid.UUID(int=1199)},
        {"valid_until": NOW},
        {"generation": 2},
    ],
)
def test_finance05_current_enrollment_is_specific_to_account_capability_and_generation(
    change: dict[str, Any],
) -> None:
    with pytest.raises(ExposureError):
        admission_bound(REQUEST, PRICE, BOUND, replace(ENROLLMENT, **change), now=NOW)


@pytest.mark.parametrize("value", [True, 0, -1, 257])
def test_finance06_unbounded_or_boolean_retry_limits_refuse(value: int) -> None:
    with pytest.raises(ExposureError):
        replace(BOUND, maximum_billable_requests=value)


@pytest.mark.parametrize(
    "amount",
    [Decimal("NaN"), Decimal("Infinity"), Decimal("-1"), Decimal("1e16"), Decimal("1e-13")],
)
def test_finance07_fee_bound_must_be_exact_finite_representable(amount: Decimal) -> None:
    with pytest.raises(ValueError):
        replace(BOUND, maximum_fee_per_request=amount)


def test_finance08_duplicate_meters_and_extra_meters_cannot_hide_pricing_gaps() -> None:
    with pytest.raises(ExposureError):
        replace(BOUND, meters=(BOUND.meters[0], BOUND.meters[0]))
    with pytest.raises(ExposureError):
        admission_bound(
            REQUEST,
            PRICE,
            replace(BOUND, meters=(*BOUND.meters, MeterCeiling("extra", "TOKEN", Decimal(1)))),
            ENROLLMENT,
            now=NOW,
        )


def test_finance09_bound_never_trusts_request_max_tokens_without_complete_certificate() -> None:
    with pytest.raises(ExposureError):
        admission_bound(REQUEST, PRICE, None, ENROLLMENT, now=NOW)  # type: ignore[arg-type]
    assert RESERVATION.state is HoldState.CLAIMED


def test_finance10_resolution_preserves_expense_and_releases_only_original_hold_in_plan() -> None:
    plan = plan_resolution(
        TERMINAL,
        CERTIFICATE,
        ENROLLMENT,
        SNAPSHOT,
        expected_budget_revision=3,
        expected_reservation_revision=2,
        now=NOW,
    )
    assert plan.next_budget.net_expense == SNAPSHOT.net_expense == Decimal(7)
    assert plan.next_budget.held == Decimal(1) and SNAPSHOT.held == Decimal(4)
    assert plan.claim_id == CLAIM and plan.expected_reservation_revision == 2
    assert plan.next_budget.revision == 4 and RESERVATION.state is HoldState.CLAIMED


@pytest.mark.parametrize("status", [TerminalStatus.UNKNOWN, TerminalStatus.PARTIAL])
def test_finance11_unknown_partial_timeout_never_release_exposure(status: TerminalStatus) -> None:
    certificate = replace(CERTIFICATE, status=status, actual_total=None)
    with pytest.raises(ExposureError, match="retain exposure"):
        plan_resolution(
            TERMINAL,
            certificate,
            ENROLLMENT,
            SNAPSHOT,
            expected_budget_revision=3,
            expected_reservation_revision=2,
            now=NOW,
        )
    with pytest.raises(ExposureError):
        replace(certificate, actual_total=Decimal(0))


def test_finance12_zero_is_explicit_verified_evidence_not_missing_observation_default() -> None:
    terminal = replace(
        TERMINAL,
        effects=(),
        invocation_reconciliation=replace(
            CENSUS, attempts=(replace(CENSUS.attempts[0], closure=AttemptClosure.VERIFIED_ZERO),)
        ),
    )
    certificate = TerminalCertificate(
        attestation(terminal.fingerprint()), TerminalStatus.VERIFIED_ZERO, Decimal(0)
    )
    result = plan_resolution(
        terminal,
        certificate,
        ENROLLMENT,
        SNAPSHOT,
        expected_budget_revision=3,
        expected_reservation_revision=2,
        now=NOW,
    )
    assert result.next_budget.held == 1
    with pytest.raises(ExposureError):
        replace(certificate, actual_total=Decimal(1))
    with pytest.raises(ExposureError):
        replace(certificate, actual_total=None)


@pytest.mark.parametrize(
    "change",
    [
        {"financial_account_id": uuid.UUID(int=1199)},
        {"currency": "EUR"},
        {"attribution": replace(REQUEST.attribution, project_id=uuid.UUID(int=1199))},
        {"attribution": replace(REQUEST.attribution, attempt_id=uuid.UUID(int=1199))},
    ],
)
def test_finance13_physical_expense_cannot_be_reattributed_to_another_hold(
    change: dict[str, Any],
) -> None:
    with pytest.raises(ExposureError):
        replace(TERMINAL, effects=(replace(EFFECT, statement=replace(STATEMENT, **change)),))


def test_finance14_duplicate_economic_identity_is_not_two_postings_even_with_new_observation() -> (
    None
):
    other = replace(
        EFFECT,
        posting_id=uuid.UUID(int=1199),
        statement=replace(STATEMENT, observation_id=uuid.UUID(int=1198)),
    )
    with pytest.raises(ExposureError, match="duplicate economic"):
        replace(TERMINAL, effects=(EFFECT, other))


def test_finance15_correction_is_latest_target_not_sum_of_revisions() -> None:
    correction = replace(
        STATEMENT,
        kind="CORRECTION",
        source_revision=1,
        expected_sequence=1,
        target_amount=Decimal(1),
    )
    terminal = replace(TERMINAL, effects=(replace(EFFECT, statement=correction),))
    certificate = replace(
        CERTIFICATE, attestation=attestation(terminal.fingerprint()), actual_total=Decimal(1)
    )
    assert terminal.actual_total() == Decimal(1)
    assert plan_resolution(
        terminal,
        certificate,
        ENROLLMENT,
        SNAPSHOT,
        expected_budget_revision=3,
        expected_reservation_revision=2,
        now=NOW,
    )
    with pytest.raises(ExposureError):
        replace(
            terminal,
            effects=(EFFECT, replace(EFFECT, posting_id=uuid.UUID(int=1199), statement=correction)),
        )


@pytest.mark.parametrize(
    "change",
    [
        {"reconciled": False},
        {"revision": 4},
        {"held": Decimal(2)},
        {"financial_account_id": uuid.UUID(int=1199)},
        {"currency": "EUR"},
    ],
)
def test_finance16_current_projection_reconciliation_and_hold_coverage_required(
    change: dict[str, Any],
) -> None:
    with pytest.raises(ExposureError):
        plan_resolution(
            TERMINAL,
            CERTIFICATE,
            ENROLLMENT,
            replace(SNAPSHOT, **change),
            expected_budget_revision=3,
            expected_reservation_revision=2,
            now=NOW,
        )


def test_finance17_old_claim_revision_and_mode_content_cannot_reuse_verifier_result() -> None:
    changed = replace(
        TERMINAL,
        reservation=replace(RESERVATION, state=HoldState.UNCERTAIN, revision=3),
        invocation_reconciliation=replace(
            CENSUS, attempts=(replace(CENSUS.attempts[0], reservation_revision=3),)
        ),
    )
    for terminal in (
        changed,
        replace(TERMINAL, request=replace(REQUEST, mode_generation=2)),
        replace(
            TERMINAL,
            reconciliation_sha256="sha256:" + "b" * 64,
            invocation_reconciliation=replace(
                CENSUS,
                attempts=(replace(CENSUS.attempts[0], reconciliation_sha256="sha256:" + "b" * 64),),
            ),
        ),
    ):
        with pytest.raises(ExposureError):
            plan_resolution(
                terminal,
                CERTIFICATE,
                ENROLLMENT,
                SNAPSHOT,
                expected_budget_revision=3,
                expected_reservation_revision=terminal.reservation.revision,
                now=NOW,
            )


def test_finance18_credit_and_above_cap_actual_are_retained_without_repricing() -> None:
    cases: list[tuple[Decimal, ExpenseKind]] = [(Decimal(-1), "CREDIT"), (Decimal(25), "REPORT")]
    for amount, kind in cases:
        statement = replace(STATEMENT, target_amount=amount, kind=kind)
        terminal = replace(TERMINAL, effects=(replace(EFFECT, statement=statement),))
        certificate = replace(
            CERTIFICATE, attestation=attestation(terminal.fingerprint()), actual_total=amount
        )
        plan = plan_resolution(
            terminal,
            certificate,
            ENROLLMENT,
            replace(SNAPSHOT, net_expense=amount),
            expected_budget_revision=3,
            expected_reservation_revision=2,
            now=NOW,
        )
        assert plan.next_budget.net_expense == amount


def test_finance19_zero_status_and_order_independent_terminal_replay() -> None:
    with pytest.raises(ExposureError, match="verified-zero"):
        replace(CERTIFICATE, actual_total=Decimal(0))
    second = RetainedEffect(uuid.UUID(int=1199), replace(STATEMENT, economic_key="economic-2"))
    first = replace(TERMINAL, effects=(EFFECT, second))
    reordered = replace(first, effects=(second, EFFECT))
    assert first.fingerprint() == reordered.fingerprint()
    assert first.actual_total() == Decimal(4)


@pytest.mark.parametrize("now", [NOW - timedelta(microseconds=1), NOW + timedelta(seconds=30)])
def test_finance20_terminal_freshness_rechecked_before_release_plan(now: datetime) -> None:
    with pytest.raises(ExposureError):
        plan_resolution(
            TERMINAL,
            CERTIFICATE,
            ENROLLMENT,
            SNAPSHOT,
            expected_budget_revision=3,
            expected_reservation_revision=2,
            now=now,
        )


def test_finance21_cap_overflow_does_not_round_or_shrink_a_bound() -> None:
    huge = replace(BOUND, maximum_fee_per_request=Decimal("9999999999999999"))
    with pytest.raises(ValueError):
        admission_bound(REQUEST, PRICE, huge, ENROLLMENT, now=NOW)


def test_finance22_held_intent_is_not_a_claim_and_changed_claim_cannot_reuse_proof() -> None:
    with pytest.raises(ExposureError):
        replace(TERMINAL, reservation=replace(RESERVATION, state=HoldState.HELD, claim_id=None))
    terminal = replace(
        TERMINAL,
        reservation=replace(RESERVATION, claim_id=uuid.UUID(int=1199)),
        invocation_reconciliation=replace(
            CENSUS, attempts=(replace(CENSUS.attempts[0], claim_id=uuid.UUID(int=1199)),)
        ),
    )
    with pytest.raises(ExposureError):
        plan_resolution(
            terminal,
            CERTIFICATE,
            ENROLLMENT,
            SNAPSHOT,
            expected_budget_revision=3,
            expected_reservation_revision=2,
            now=NOW,
        )


@pytest.mark.parametrize("quantity", [Decimal("0.1"), Decimal("1.999999999")])
def test_finance23_discrete_token_ceiling_cannot_understate_whole_billable_tokens(
    quantity: Decimal,
) -> None:
    with pytest.raises(ExposureError, match="whole tokens"):
        MeterCeiling("input/v1", "TOKEN", quantity)


@pytest.mark.parametrize("closure", [AttemptClosure.UNKNOWN, AttemptClosure.INCOMPLETE])
def test_finance24_unknown_sibling_blocks_release_even_with_fresh_final_target_proof(
    closure: AttemptClosure,
) -> None:
    sibling = InvocationAttempt(uuid.UUID(int=1199), 2, 1, H, closure, None, None, None, None)
    census = replace(CENSUS, attempts=(*CENSUS.attempts, sibling), retained_attempt_count=2)
    terminal = replace(TERMINAL, invocation_reconciliation=census)
    certificate = replace(CERTIFICATE, attestation=attestation(terminal.fingerprint()))
    with pytest.raises(ExposureError, match="unknown/incomplete attempts"):
        plan_resolution(
            terminal,
            certificate,
            ENROLLMENT,
            SNAPSHOT,
            expected_budget_revision=3,
            expected_reservation_revision=2,
            now=NOW,
        )
    assert SNAPSHOT.held == 4 and RESERVATION.state is HoldState.CLAIMED


def test_finance25_complete_verified_unsent_sibling_has_explicit_retained_evidence() -> None:
    sibling = InvocationAttempt(
        uuid.UUID(int=1199), 2, 1, H, AttemptClosure.VERIFIED_UNSENT, None, None, None, H
    )
    census = replace(CENSUS, attempts=(*CENSUS.attempts, sibling), retained_attempt_count=2)
    terminal = replace(TERMINAL, invocation_reconciliation=census)
    certificate = replace(CERTIFICATE, attestation=attestation(terminal.fingerprint()))
    assert (
        plan_resolution(
            terminal,
            certificate,
            ENROLLMENT,
            SNAPSHOT,
            expected_budget_revision=3,
            expected_reservation_revision=2,
            now=NOW,
        ).next_budget.held
        == 1
    )
    with pytest.raises(ExposureError):
        replace(sibling, reconciliation_sha256=None)
    with pytest.raises(ExposureError):
        replace(sibling, claim_id=CLAIM)


@pytest.mark.parametrize(
    "change",
    [
        {"retained_attempt_count": 2},
        {"retained_attempt_count": True},
        {"attempts": ()},
        {"attempts": (CENSUS.attempts[0], CENSUS.attempts[0]), "retained_attempt_count": 2},
        {"attempts": (replace(CENSUS.attempts[0], ordinal=2),)},
    ],
)
def test_finance26_count_gap_duplicate_or_missing_attempt_census_refuses(
    change: dict[str, Any],
) -> None:
    with pytest.raises(ExposureError):
        replace(CENSUS, **change)


def test_finance27_changed_sibling_revision_or_inventory_cannot_reuse_old_certificate() -> None:
    sibling = InvocationAttempt(
        uuid.UUID(int=1199), 2, 1, H, AttemptClosure.VERIFIED_UNSENT, None, None, None, H
    )
    terminal = replace(
        TERMINAL,
        invocation_reconciliation=replace(
            CENSUS, attempts=(*CENSUS.attempts, sibling), retained_attempt_count=2
        ),
    )
    certificate = replace(CERTIFICATE, attestation=attestation(terminal.fingerprint()))
    changed = replace(
        terminal,
        invocation_reconciliation=replace(
            terminal.invocation_reconciliation,
            attempts=(CENSUS.attempts[0], replace(sibling, revision=2)),
        ),
    )
    with pytest.raises(ExposureError):
        plan_resolution(
            changed,
            certificate,
            ENROLLMENT,
            SNAPSHOT,
            expected_budget_revision=3,
            expected_reservation_revision=2,
            now=NOW,
        )


def test_finance28_other_invocation_or_wrong_target_census_cannot_release() -> None:
    with pytest.raises(ExposureError):
        replace(
            TERMINAL, invocation_reconciliation=replace(CENSUS, invocation_id=uuid.UUID(int=1199))
        )
    with pytest.raises(ExposureError):
        replace(
            TERMINAL,
            invocation_reconciliation=replace(
                CENSUS, attempts=(replace(CENSUS.attempts[0], reservation_id=uuid.UUID(int=1199)),)
            ),
        )


@pytest.mark.parametrize("change", [{"revision": 2**53}, {"reservation_revision": 2**53}])
def test_finance29_census_capture_must_have_exact_canonical_integer_encoding(
    change: dict[str, Any],
) -> None:
    with pytest.raises(ExposureError, match="canonical integer range"):
        replace(CENSUS.attempts[0], **change)


def test_finance30_verified_zero_and_final_census_classifications_must_agree() -> None:
    terminal = replace(TERMINAL, effects=())
    certificate = TerminalCertificate(
        attestation(terminal.fingerprint()), TerminalStatus.VERIFIED_ZERO, Decimal(0)
    )
    with pytest.raises(ExposureError, match="closure and explicit terminal status"):
        plan_resolution(
            terminal,
            certificate,
            ENROLLMENT,
            SNAPSHOT,
            expected_budget_revision=3,
            expected_reservation_revision=2,
            now=NOW,
        )
