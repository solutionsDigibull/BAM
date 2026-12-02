"""#1347: signed assurance, independent role grants, and recent active authentication."""

from datetime import UTC, datetime
from typing import Any

import jwt
import pytest
from sbam_api.core.auth import CurrentUser, TokenVerifier
from sbam_api.core.conventions import ApiError
from sbam_api.identity.assurance import require_assurance
from sbam_contracts.api import ErrorCode
from test_auth import AUDIENCE, ISSUER, FakeJwks, Realm

EPOCH = 1_700_000_000
NOW = datetime.fromtimestamp(EPOCH, UTC)


@pytest.fixture(scope="module")
def realm() -> Realm:
    return Realm()


def signed(realm: Realm, **changes: Any) -> CurrentUser:
    token = realm.token(
        **{
            "acr": "2",
            "auth_time": EPOCH,
            "email_verified": True,
            "email": "operator@example.test",
            "sid": "session",
            **changes,
        }
    )
    return TokenVerifier(ISSUER, AUDIENCE, FakeJwks(realm)).verify(token)


def test_assur_t01_signed_claims_are_preserved_without_granting_a_role(realm: Realm) -> None:
    user = signed(realm)
    assert (user.acr, user.auth_time, user.email_verified) == ("2", EPOCH, True)
    assert require_assurance(user, minimum=2, max_age=300, now=NOW) is user
    assert user.roles == {"sbam-fde"}  # assurance does not promote a tenant user


def test_assur_t01_tampering_with_signature_is_rejected_before_assurance(realm: Realm) -> None:
    token = realm.token(acr="2", email_verified=True)
    body, signature = token.rsplit(".", 1)
    forged = body + "." + ("A" if signature[0] != "A" else "B") + signature[1:]
    with pytest.raises(ApiError) as error:
        TokenVerifier(ISSUER, AUDIENCE, FakeJwks(realm)).verify(forged)
    assert error.value.status == 401 and error.value.headers == {"WWW-Authenticate": "Bearer"}
    unsigned = jwt.encode({"acr": "2", "email_verified": True}, key="", algorithm="none")
    with pytest.raises(ApiError):
        TokenVerifier(ISSUER, AUDIENCE, FakeJwks(realm)).verify(unsigned)


@pytest.mark.parametrize(
    "changes",
    [
        {"acr": None},
        {"acr": 2},
        {"acr": ["2"]},
        {"acr": "02"},
        {"acr": "2.0"},
        {"acr": "3"},
        {"acr": "vendor:high"},
        {"acr": "2" * 65},
        {"sid": None},
        {"sid": " "},
        {"email": None},
        {"email": "invalid"},
        {"email_verified": False},
        {"email_verified": "true"},
        {"email_verified": 1},
    ],
)
def test_assur_t02_unproven_claims_fail_closed(realm: Realm, changes: dict[str, Any]) -> None:
    with pytest.raises(ApiError) as error:
        require_assurance(signed(realm, **changes), minimum=2, now=NOW)
    assert error.value.status == 401 and error.value.code == ErrorCode.UNAUTHENTICATED
    assert 'acr_values="2"' in error.value.headers["WWW-Authenticate"]


@pytest.mark.parametrize(
    "acr,minimum,allowed", [("1", 1, True), ("1", 2, False), ("2", 1, True), ("2", 2, True)]
)
def test_assur_t02_only_explicit_realm_assurance_values_satisfy_policy(
    realm: Realm, acr: str, minimum: int, allowed: bool
) -> None:
    user = signed(realm, acr=acr)
    if allowed:
        assert require_assurance(user, minimum=minimum, now=NOW) is user
    else:
        with pytest.raises(ApiError):
            require_assurance(user, minimum=minimum, now=NOW)


@pytest.mark.parametrize("claim", [None, True, False, "1700000000", 1700000000.0, -1, 2**64])
def test_assur_t03_freshness_requires_an_integer_authentication_time(
    realm: Realm, claim: Any
) -> None:
    user = signed(realm, auth_time=claim)
    assert user.auth_time is None
    with pytest.raises(ApiError):
        require_assurance(user, minimum=2, max_age=300, now=NOW)


@pytest.mark.parametrize(
    "age,allowed", [(-6, False), (-5, True), (0, True), (300, True), (301, False)]
)
def test_assur_t03_authentication_age_and_future_skew_boundaries(
    realm: Realm, age: int, allowed: bool
) -> None:
    user = signed(realm, auth_time=EPOCH - age)
    if allowed:
        assert require_assurance(user, minimum=2, max_age=300, now=NOW) is user
    else:
        with pytest.raises(ApiError):
            require_assurance(user, minimum=2, max_age=300, now=NOW)


def test_assur_t03_new_token_issuance_does_not_refresh_active_authentication(realm: Realm) -> None:
    # Realm.token uses the actual current clock for iat/exp, while authentication was earlier.
    user = signed(realm, auth_time=EPOCH - 301)
    with pytest.raises(ApiError) as error:
        require_assurance(user, minimum=2, max_age=300, now=NOW)
    assert error.value.headers == {
        "WWW-Authenticate": (
            'Bearer error="insufficient_user_authentication", ' 'acr_values="2", max_age="300"'
        )
    }


def test_assur_t03_freshness_is_optional_for_ordinary_verified_access(realm: Realm) -> None:
    user = signed(realm, auth_time=None)
    assert require_assurance(user, minimum=2, now=NOW) is user


@pytest.mark.parametrize(
    "policy",
    [
        {"minimum": True},
        {"minimum": 0},
        {"minimum": 3},
        {"minimum": "2"},
        {"max_age": -1},
        {"max_age": True},
        {"max_age": "300"},
        {"max_age": 86401},
    ],
)
def test_assur_t04_header_policy_cannot_be_injected(realm: Realm, policy: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        require_assurance(signed(realm), **{"minimum": 2, "now": NOW, **policy})


def test_assur_t04_naive_clock_is_a_configuration_error(realm: Realm) -> None:
    with pytest.raises(ValueError, match="time zone"):
        require_assurance(signed(realm), minimum=2, now=NOW.replace(tzinfo=None))
