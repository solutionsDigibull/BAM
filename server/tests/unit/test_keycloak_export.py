"""Realm export must preserve full managed-profile policy, including component identity."""

import json
from copy import deepcopy
from typing import Any

import pytest
from keycloak_export import assert_subset


def component() -> dict[str, Any]:
    return {
        "providerId": "declarative-user-profile",
        "config": {
            "kc.user.profile.config": [
                json.dumps(
                    {
                        "attributes": [
                            {
                                "name": "sbam_provisioning_operation",
                                "permissions": {"edit": ["admin"]},
                            }
                        ],
                        "groups": [],
                    }
                )
            ]
        },
    }


def test_profile_export_matches_provider_identity_and_json_semantics() -> None:
    expected = component()
    actual = deepcopy(expected)
    actual.update(id="generated", subComponents={})
    actual["config"]["kc.user.profile.config"][0] = json.dumps(
        json.loads(actual["config"]["kc.user.profile.config"][0]), indent=2
    )
    assert_subset([expected], [actual], "realm.components.profile")


@pytest.mark.parametrize(
    "mutation",
    [
        "missing",
        "duplicate",
        "provider",
        "missing_config",
        "permission",
        "case",
        "extra",
        "missing_attribute",
    ],
)
def test_profile_export_refuses_lost_or_changed_policy(mutation: str) -> None:
    expected = component()
    actual = deepcopy(expected)
    rows = [actual]
    if mutation == "missing":
        rows = []
    elif mutation == "duplicate":
        rows.append(deepcopy(actual))
    elif mutation == "provider":
        actual["providerId"] = "wrong"
    elif mutation == "missing_config":
        actual["config"] = {}
    else:
        profile = json.loads(actual["config"]["kc.user.profile.config"][0])
        if mutation == "permission":
            profile["attributes"][0]["permissions"]["edit"] = ["user"]
        elif mutation == "case":
            profile["attributes"][0]["permissions"]["edit"] = ["ADMIN"]
        elif mutation == "extra":
            profile["unmanagedAttributePolicy"] = "ENABLED"
        else:
            profile["attributes"] = []
        actual["config"]["kc.user.profile.config"][0] = json.dumps(profile)
    with pytest.raises(AssertionError):
        assert_subset([expected], rows, "realm.components.profile")


@pytest.mark.parametrize("identity", ["clientId", "name"])
def test_existing_export_identities_preserve_recursive_assertions(identity: str) -> None:
    assert_subset(
        [{identity: "one", "enabled": True}],
        [{identity: "one", "enabled": True, "id": "generated"}],
        "realm.existing",
    )
    with pytest.raises(AssertionError):
        assert_subset(
            [{identity: "one", "enabled": True}],
            [{identity: "one", "enabled": False}],
            "realm.existing",
        )


def test_unknown_list_identity_has_a_clear_assertion() -> None:
    with pytest.raises(AssertionError, match="unsupported list identity"):
        assert_subset([{"unknown": "x"}], [{"unknown": "x"}], "realm.unknown")
