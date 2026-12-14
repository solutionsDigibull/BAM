"""Exact scope inventory and deny-first financial exposure, no policy installation."""

import pytest
from sbam_api.financial_reservations.models import FinancialReservation
from sbam_api.tenancy.exposure_specs import exposure_for
from sbam_api.tenancy.policy_catalog import (
    Classification,
    Gate,
    barrier_targets,
    policy_for,
)
from sbam_api.tenancy.principal_sessions import PrincipalPurpose


@pytest.mark.parametrize(
    "name,locator",
    [
        ("consumer_receipts", "tenant_id"),
        ("consumer_conflicts", "tenant_id"),
        ("financial_budgets", None),
        ("financial_budget_events", None),
        ("financial_reservations", "tenant_id"),
    ],
)
def test_financial_catalog01_no_generic_purpose_or_exposure(name: str, locator: str | None) -> None:
    policy = policy_for("sbam", name)
    assert policy.classification is Classification.SECURITY_AUTHORITY
    assert policy.tenant_locator == locator
    assert policy.allowed_purposes == frozenset()
    assert Gate.SECURITY_AUTHORITY in policy.gates
    spec = exposure_for(name)
    assert spec.privileges == {}
    assert all(purpose not in spec.privileges for purpose in PrincipalPurpose)


def test_financial_catalog02_nullable_tenant_is_candidate_not_a_wildcard_or_install() -> None:
    assert FinancialReservation.__table__.columns.tenant_id.nullable
    targets = barrier_targets()
    assert ("sbam", "financial_reservations", "tenant_id") in targets
    assert not any(
        table in ("financial_budgets", "financial_budget_events") for _, table, _ in targets
    )
    # A pure candidate list grants/installs nothing. The exposure spec still denies
    # NULL and non-NULL rows alike because no role receives any table privilege.
    assert exposure_for("financial_reservations").privileges == {}
