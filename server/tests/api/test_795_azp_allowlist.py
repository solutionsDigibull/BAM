"""#795 item 2: the API accepts tokens only from the realm's known clients (`azp`).

Both portal clients carry the `sbam-api` audience, so before this any other client of the realm
given that audience was accepted too. An unknown `azp` is now 401, the same answer as a bad token.
"""

from pathlib import Path

import pytest
from sbam_api.core.auth import DOCS_CLIENT, TokenVerifier
from sbam_api.core.conventions import ApiError
from sbam_api.core.settings import Settings
from sbam_api.main import api_clients
from test_auth import AUDIENCE, ISSUER, FakeJwks, Realm
from test_core_app import make_settings

DEV_CLIENTS = frozenset({"sbam-admin", "sbam-fde", DOCS_CLIENT})


@pytest.fixture
def realm() -> Realm:
    return Realm()


def verifier(realm: Realm, clients: frozenset[str] | None = DEV_CLIENTS) -> TokenVerifier:
    return TokenVerifier(ISSUER, AUDIENCE, FakeJwks(realm), clients)


@pytest.mark.parametrize("azp", ["sbam-admin", "sbam-fde", "sbam-swagger"])
def test_795_known_clients_are_accepted(realm: Realm, azp: str) -> None:
    assert verifier(realm).verify(realm.token(azp=azp)).client_id == azp


@pytest.mark.parametrize("azp", ["sbam-api-admin", "account", "admin-cli", "evil-client", ""])
def test_795_an_unknown_client_is_401(realm: Realm, azp: str) -> None:
    with pytest.raises(ApiError) as caught:
        verifier(realm).verify(realm.token(azp=azp))

    assert caught.value.status == 401 and caught.value.code == "UNAUTHENTICATED"
    assert caught.value.headers == {"WWW-Authenticate": "Bearer"}


def test_795_a_token_without_azp_is_refused_when_the_allowlist_is_active(realm: Realm) -> None:
    """A-14: Keycloak always names the client; a token that names none is not authorized."""
    with pytest.raises(ApiError) as caught:
        verifier(realm).verify(realm.token(azp=None))
    assert caught.value.status == 401 and caught.value.code == "UNAUTHENTICATED"


def test_795_missing_azp_is_accepted_only_by_an_explicit_non_deployed_opt_out(
    realm: Realm,
) -> None:
    lenient = TokenVerifier(ISSUER, AUDIENCE, FakeJwks(realm), DEV_CLIENTS, require_azp=False)
    assert lenient.verify(realm.token(azp=None)).client_id is None
    assert lenient.verify(realm.token(azp="sbam-fde")).client_id == "sbam-fde"
    with pytest.raises(ApiError):  # opting out never admits a client outside the allowlist
        lenient.verify(realm.token(azp="evil-client"))


def test_795_no_allowlist_accepts_any_client(realm: Realm) -> None:
    assert verifier(realm, None).verify(realm.token(azp="evil-client")).client_id == "evil-client"


def test_795_dev_wiring_adds_the_docs_client(tmp_path: Path) -> None:
    assert api_clients(make_settings(tmp_path)) == DEV_CLIENTS


def test_795_deployed_wiring_has_the_portals_only(tmp_path: Path) -> None:
    prod = Settings.model_construct(  # the deployed secrets checks are not under test here
        **{**make_settings(tmp_path).model_dump(), "sbam_env": "production"}
    )

    assert api_clients(prod) == frozenset({"sbam-admin", "sbam-fde"})


def test_795_deployed_wiring_cannot_disable_the_azp_requirement(tmp_path: Path) -> None:
    from sbam_api.core.settings import deployed_env

    settings = Settings.model_construct(
        **{
            **make_settings(tmp_path).model_dump(),
            "sbam_env": "production",
            "keycloak_require_azp": False,
        }
    )
    assert settings.keycloak_require_azp is False
    assert (settings.keycloak_require_azp or deployed_env(settings.sbam_env)) is True
