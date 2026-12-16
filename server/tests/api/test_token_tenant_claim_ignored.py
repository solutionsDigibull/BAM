"""Isolation: under fixed-LOGIN routing the Keycloak token's tenant claim is IGNORED.

Keycloak is identity only. The tenant comes from BAM's signed, session-bound workspace context."""

import pytest
from sbam_api.core.auth import TokenVerifier
from test_auth import AUDIENCE, ISSUER, TENANT_A, FakeJwks, Realm


@pytest.fixture(scope="module")
def realm() -> Realm:
    return Realm()


def test_default_trusts_the_single_org_claim_as_before(realm: Realm) -> None:
    user = TokenVerifier(ISSUER, AUDIENCE, FakeJwks(realm)).verify(realm.token())
    assert user.tenant_id == TENANT_A


def test_routing_on_ignores_the_claim_even_when_it_names_exactly_one_tenant(realm: Realm) -> None:
    verifier = TokenVerifier(ISSUER, AUDIENCE, FakeJwks(realm), trust_tenant_claim=False)
    assert verifier.verify(realm.token()).tenant_id is None
    assert verifier.verify(realm.token(tenant_id=None)).tenant_id is None
