"""Canonical provisioning markers are managed and unavailable to end users (#1396)."""

import hashlib
import json
import re
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sbam_api.identity.provisioning_provider import BINDING, MARKER, TENANT, ProvisioningTarget

REALM = Path(__file__).resolve().parents[3] / "compose/keycloak/realm-bullm.json"
PROVIDER = "org.keycloak.userprofile.UserProfileProvider"
MARKERS = {MARKER, BINDING, TENANT}


def profile() -> dict[str, Any]:
    realm = json.loads(REALM.read_text())
    components = realm["components"][PROVIDER]
    assert len(components) == 1
    assert components[0]["providerId"] == "declarative-user-profile"
    configurations = components[0]["config"]["kc.user.profile.config"]
    assert len(configurations) == 1
    value: dict[str, Any] = json.loads(configurations[0])
    return value


def test_profile_t01_preserves_the_complete_pinned_default() -> None:
    value = profile()
    names = [a["name"] for a in value["attributes"]]
    assert len(names) == len(set(names)) == 7
    assert set(names) == {"username", "email", "firstName", "lastName", *MARKERS}
    value["attributes"] = [a for a in value["attributes"] if a["name"] not in MARKERS]
    # Canonical JSON of Keycloak26.8.0's complete default profile, including groups/validators:
    # services/src/main/resources/org/keycloak/userprofile/config/keycloak-default-user-profile.json
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    assert hashlib.sha256(canonical).hexdigest() == (
        "3fa3c26597f8e8c592a2390033a22f1045a94cf3cd0b3b32eeb2a1730165ff80"
    )


@pytest.mark.parametrize("name", sorted(MARKERS))
def test_profile_t02_markers_are_optional_single_values_for_admin_only(name: str) -> None:
    attribute = next(a for a in profile()["attributes"] if a["name"] == name)
    assert attribute["permissions"] == {"view": ["admin"], "edit": ["admin"]}
    assert attribute["multivalued"] is False
    assert "required" not in attribute  # Existing accounts need no fake ownership marker.


@pytest.mark.parametrize("operator", [False, True])
def test_profile_t02_accepts_actual_provider_attribute_shapes(operator: bool) -> None:
    target = ProvisioningTarget(
        UUID("10000000-0000-4000-8000-000000000001"),
        "synthetic@example.test",
        ("super-admin",) if operator else ("sbam-fde",),
        None if operator else UUID("20000000-0000-4000-8000-000000000002"),
        None if operator else UUID("30000000-0000-4000-8000-000000000003"),
    )
    attributes = {a["name"]: a for a in profile()["attributes"]}
    for name, values in target.attributes().items():
        assert len(values) == 1
        assert re.fullmatch(attributes[name]["validations"]["pattern"]["pattern"], values[0])


@pytest.mark.parametrize("name", sorted(MARKERS))
@pytest.mark.parametrize("value", ["", "foreign", "x\n", "../tenant", "A" * 64])
def test_profile_t02_refuses_malformed_marker_shapes(name: str, value: str) -> None:
    attribute = next(a for a in profile()["attributes"] if a["name"] == name)
    assert re.fullmatch(attribute["validations"]["pattern"]["pattern"], value) is None


def test_profile_t04_disables_unmanaged_attributes_without_marker_token_claims() -> None:
    assert profile().get("unmanagedAttributePolicy") is None
    realm = json.loads(REALM.read_text())
    for source in [*realm["clients"], *realm["clientScopes"]]:
        assert not MARKERS.intersection(
            mapper.get("config", {}).get("user.attribute")
            for mapper in source.get("protocolMappers", [])
        )
