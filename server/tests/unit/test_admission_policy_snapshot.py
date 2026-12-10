"""Retained policy metadata invariants, not actual live-policy/authority/admission proof."""

import copy
import uuid
from dataclasses import replace
from decimal import Decimal, Inexact, localcontext

import pytest
from sbam_api.llm_admission.policy_snapshot import (
    TOKEN_DEFINITION,
    CapPolicySnapshot,
    MonetaryProfile,
    PolicySnapshotError,
    decode_policy,
)
from sbam_contracts.budget import BudgetCaps

TENANT, PROJECT, ROW = (uuid.UUID(int=i) for i in (811, 812, 813))
PROFILE = MonetaryProfile("legacy-estimate/v1", Decimal(20), Decimal(10), Decimal(1))
SNAPSHOT = CapPolicySnapshot(TENANT, PROJECT, ROW, 1, BudgetCaps(), PROFILE)


def test_snapshot_t01_existing_cap_contract_roundtrips_and_document_is_fresh() -> None:
    document = SNAPSHOT.document()
    decoded = decode_policy(document)
    assert decoded == SNAPSHOT and decoded.fingerprint() == SNAPSHOT.fingerprint()
    document["caps"]["workflow_tokens"] = 123
    assert SNAPSHOT.caps.workflow_tokens == BudgetCaps().workflow_tokens
    assert SNAPSHOT.document() != document


def test_snapshot_t02_absent_row_requires_exact_explicit_default() -> None:
    default = replace(SNAPSHOT, cap_source_id=None, cap_source_version=0)
    assert decode_policy(default.document()) == default
    assert default.document()["cap_source"]["token_definition"] == TOKEN_DEFINITION
    assert default.fingerprint() != SNAPSHOT.fingerprint()
    with pytest.raises(PolicySnapshotError, match="default"):
        replace(default, caps=BudgetCaps(workflow_tokens=3000000))
    with pytest.raises(PolicySnapshotError, match="zero"):
        replace(default, cap_source_version=1)


@pytest.mark.parametrize("version", [True, 0, -1, 2**63])
def test_snapshot_t03_stored_row_version_is_exact_bounded_identity(version: int) -> None:
    with pytest.raises(PolicySnapshotError):
        replace(SNAPSHOT, cap_source_version=version)


def test_snapshot_t04_policy_revision_and_scope_changes_cannot_reuse_identity() -> None:
    fingerprint = SNAPSHOT.fingerprint()
    for changed in (
        replace(SNAPSHOT, cap_source_version=2),
        replace(SNAPSHOT, tenant_id=uuid.UUID(int=899)),
        replace(SNAPSHOT, project_id=uuid.UUID(int=899)),
        replace(SNAPSHOT, cap_source_id=uuid.UUID(int=899)),
        replace(SNAPSHOT, monetary=replace(PROFILE, project_usd=Decimal("9.999999999999"))),
        replace(SNAPSHOT, caps=BudgetCaps(workflow_tokens=3000000)),
    ):
        assert changed.fingerprint() != fingerprint


@pytest.mark.parametrize(
    "amount",
    [
        Decimal(0),
        Decimal("-0"),
        Decimal("0.000000000001"),
        Decimal("9999999999999999.999999999999"),
        None,
    ],
)
def test_snapshot_t05_exact_monetary_limits_roundtrip_without_float(amount: Decimal | None) -> None:
    snapshot = replace(SNAPSHOT, monetary=replace(PROFILE, tenant_usd=amount))
    decoded = decode_policy(snapshot.document())
    assert decoded.fingerprint() == snapshot.fingerprint()
    assert decoded.monetary.tenant_usd == amount


def test_snapshot_t06_explicit_absent_limit_is_not_zero_or_actual_expense() -> None:
    disabled = replace(PROFILE, tenant_usd=None)
    zero = replace(PROFILE, tenant_usd=Decimal(0))
    assert disabled.fingerprint() != zero.fingerprint()
    assert disabled.document()["basis"] == "LEGACY_ESTIMATED_USD"
    assert disabled.document()["reservation_boundary"] == "AT_OR_ABOVE_DENIES"
    document = SNAPSHOT.document()
    document["monetary"]["basis"] = "ACTUAL_PROVIDER_EXPENSE"
    with pytest.raises(PolicySnapshotError):
        decode_policy(document)


@pytest.mark.parametrize(
    "amount",
    [Decimal("-1"), Decimal("NaN"), Decimal("Infinity"), Decimal("1e16"), Decimal("1e-13")],
)
def test_snapshot_t07_invalid_limits_cannot_be_retained(amount: Decimal) -> None:
    with pytest.raises(ValueError):
        replace(PROFILE, project_usd=amount)


def test_snapshot_t08_small_decimal_context_does_not_reprice_policy() -> None:
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        same = replace(PROFILE, tenant_usd=Decimal("20.000000000000"))
        assert same.fingerprint() == PROFILE.fingerprint()
        assert decode_policy(SNAPSHOT.document()).fingerprint() == SNAPSHOT.fingerprint()


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", True),
        ("version", 1),
        ("version", "01"),
        ("version", "9223372036854775808"),
        ("kind", "DEFAULT"),
        ("token_definition", "sha256:" + "f" * 64),
        ("id", str(uuid.UUID(int=0))),
    ],
)
def test_snapshot_t09_retained_cap_source_cannot_silently_coerce_or_upgrade(
    field: str, value: object
) -> None:
    document = SNAPSHOT.document()
    document["cap_source"][field] = value
    with pytest.raises(PolicySnapshotError):
        decode_policy(document)


@pytest.mark.parametrize(
    "field,value",
    [
        ("tenant", 20.0),
        ("tenant", 20),
        ("tenant", "20"),
        ("tenant", "020.000000000000"),
        ("tenant", "2e1"),
        ("reservation_boundary", "ALLOW_EXACT_CAP"),
        ("unit", "EUR"),
    ],
)
def test_snapshot_t10_retained_money_basis_cannot_be_reinterpreted(
    field: str, value: object
) -> None:
    document = SNAPSHOT.document()
    document["monetary"][field] = value
    with pytest.raises(PolicySnapshotError):
        decode_policy(document)


def test_snapshot_t11_unknown_fields_and_changed_profile_digest_refuse() -> None:
    document = SNAPSHOT.document()
    for field in ("caps", "cap_source", "monetary"):
        changed = copy.deepcopy(document)
        changed[field]["unreviewed"] = "extra"
        with pytest.raises(PolicySnapshotError):
            decode_policy(changed)
    document["monetary_fingerprint"] = "sha256:" + "f" * 64
    with pytest.raises(PolicySnapshotError):
        decode_policy(document)


def test_snapshot_t12_construct_bypass_does_not_create_a_second_cap_contract() -> None:
    invalid = BudgetCaps.model_construct(sub_skill_tokens=True)
    with pytest.raises(ValueError):
        replace(SNAPSHOT, caps=invalid)


def test_snapshot_t13_large_row_versions_are_strings_in_canonical_evidence() -> None:
    a = replace(SNAPSHOT, cap_source_version=2**63 - 2)
    b = replace(SNAPSHOT, cap_source_version=2**63 - 1)
    assert a.fingerprint() != b.fingerprint()
    assert decode_policy(b.document()) == b
