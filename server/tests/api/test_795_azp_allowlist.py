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


def test_795_a_token_without_azp_is_unchanged(realm: Realm) -> None:
    """Keycloak always sets `azp`; a token without it keeps today's behaviour (accepted)."""
    assert verifier(realm).verify(realm.token()).client_id is None


def test_795_no_allowlist_accepts_any_client(realm: Realm) -> None:
    assert verifier(realm, None).verify(realm.token(azp="evil-client")).client_id == "evil-client"


def test_795_dev_wiring_adds_the_docs_client(tmp_path: Path) -> None:
    assert api_clients(make_settings(tmp_path)) == DEV_CLIENTS


def test_795_deployed_wiring_has_the_portals_only(tmp_path: Path) -> None:
    prod = Settings.model_construct(  # the deployed secrets checks are not under test here
        **{**make_settings(tmp_path).model_dump(), "sbam_env": "production"}
    )

    assert api_clients(prod) == frozenset({"sbam-admin", "sbam-fde"})
