"""`build_dispatch_request`/`hold_policy_from_settings` (`finance_request.py`): pure functions, no
DB. Not wired into `client.py` yet — these tests are the "fixture-tested" half of that, per the
reviewer's explicit instruction; the real-traffic gap (no price-binding capture exists anywhere)
is a separate, named precondition (`finance-authority-contract.md` §10 and its sibling).
"""

import uuid
from decimal import Decimal

from sbam_workers.llm.finance_request import build_dispatch_request, hold_policy_from_settings
from sbam_workers.llm.store import LlmScope

TENANT, PROJECT, ACCOUNT = (uuid.UUID(int=i) for i in range(1, 4))
SCOPE = LlmScope(TENANT, PROJECT, "corr-1", "wf-1", "act-1", attempt=1)


def test_dispatch_id_matches_attributions_attempt_id() -> None:
    request = build_dispatch_request(SCOPE, "sbam-sow", ACCOUNT)
    assert request.attribution.attempt_id == request.dispatch_id
    assert request.price.financial_account_id == ACCOUNT


def test_is_deterministic_for_the_same_scope_and_alias() -> None:
    first = build_dispatch_request(SCOPE, "sbam-sow", ACCOUNT)
    second = build_dispatch_request(SCOPE, "sbam-sow", ACCOUNT)
    assert first.dispatch_id == second.dispatch_id
    assert first.invocation_id == second.invocation_id
    assert first.request_sha256 == second.request_sha256
    assert first.price.price_version_id == second.price.price_version_id
    assert first.price.price_fingerprint == second.price.price_fingerprint


def test_a_retried_attempt_gets_a_fresh_dispatch_id() -> None:
    """The dispatch_id-forever-unique hazard (79b8dc, confirmed against reserve_v1): a Temporal
    retry must never reuse a released reservation's dispatch_id."""
    retried = LlmScope(TENANT, PROJECT, "corr-1", "wf-1", "act-1", attempt=2)
    first = build_dispatch_request(SCOPE, "sbam-sow", ACCOUNT)
    second = build_dispatch_request(retried, "sbam-sow", ACCOUNT)
    assert first.dispatch_id != second.dispatch_id


def test_different_alias_is_a_different_request() -> None:
    first = build_dispatch_request(SCOPE, "sbam-sow", ACCOUNT)
    second = build_dispatch_request(SCOPE, "sbam-isatvon", ACCOUNT)
    assert first.dispatch_id == second.dispatch_id  # same call-site identity (scope+attempt)
    assert first.request_sha256 != second.request_sha256  # different economic content


def test_different_tenant_or_project_is_a_different_request() -> None:
    other_tenant = LlmScope(uuid.uuid4(), PROJECT, "corr-1", "wf-1", "act-1", attempt=1)
    first = build_dispatch_request(SCOPE, "sbam-sow", ACCOUNT)
    second = build_dispatch_request(other_tenant, "sbam-sow", ACCOUNT)
    assert first.request_sha256 != second.request_sha256


def test_hold_policy_is_flat_regardless_of_the_request() -> None:
    policy = hold_policy_from_settings("USD", Decimal("0.10"))
    request = build_dispatch_request(SCOPE, "sbam-sow", ACCOUNT)
    hold = policy(request)
    assert (hold.currency, hold.amount) == ("USD", Decimal("0.10"))
