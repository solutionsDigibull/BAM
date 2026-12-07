"""The realm must put the SIGNED authentication time in every access token.

Server-authoritative session leases (M6) anchor idle/absolute limits on `auth_time` and refuse a
token without it, and the privileged workspace switch checks its freshness. The committed realm
defines its own `basic` client scope; it once carried only `sub`, which dropped Keycloak's standard
`auth_time` mapper and made every customer request fail wherever session enforcement is on. This
was found only by running a REAL Keycloak (no mocked identity provider can show it)."""

import json
from pathlib import Path

REALM = Path(__file__).resolve().parents[3] / "compose/keycloak/realm-bullm.json"


def _realm() -> dict[str, object]:
    data: dict[str, object] = json.loads(REALM.read_text())
    return data


def test_the_basic_scope_maps_auth_time_into_the_access_token() -> None:
    scopes = {s["name"]: s for s in _realm()["clientScopes"]}  # type: ignore[attr-defined]
    mappers = {m["name"]: m for m in scopes["basic"]["protocolMappers"]}
    mapper = mappers["auth_time"]
    assert mapper["protocolMapper"] == "oidc-usersessionmodel-note-mapper"
    config = mapper["config"]
    assert config["user.session.note"] == "AUTH_TIME"
    assert config["claim.name"] == "auth_time" and config["jsonType.label"] == "long"
    assert config["access.token.claim"] == "true"


def test_every_portal_client_receives_the_basic_scope() -> None:
    clients = {c["clientId"]: c for c in _realm()["clients"]}  # type: ignore[attr-defined]
    for name in ("sbam-admin", "sbam-fde"):
        assert "basic" in clients[name]["defaultClientScopes"]


def test_the_email_scope_maps_email_verified_as_a_boolean_into_the_access_token() -> None:
    """Membership acceptance and privileged assurance require a VERIFIED email. The realm's own `email`
    scope once carried only the address, so every account looked unverified (found only when a real
    existing account tried to accept a real invitation)."""
    scopes = {s["name"]: s for s in _realm()["clientScopes"]}  # type: ignore[attr-defined]
    mappers = {m["name"]: m for m in scopes["email"]["protocolMappers"]}
    config = mappers["email verified"]["config"]
    assert mappers["email verified"]["protocolMapper"] == "oidc-usermodel-property-mapper"
    assert config["user.attribute"] == "emailVerified" and config["claim.name"] == "email_verified"
    assert config["jsonType.label"] == "boolean" and config["access.token.claim"] == "true"
    clients = {c["clientId"]: c for c in _realm()["clients"]}  # type: ignore[attr-defined]
    for name in ("sbam-admin", "sbam-fde"):
        assert "email" in clients[name]["defaultClientScopes"]
