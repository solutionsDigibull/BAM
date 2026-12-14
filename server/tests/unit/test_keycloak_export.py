"""Realm export must preserve full managed-profile policy, including component identity."""

import importlib.util
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from keycloak_export import assert_subset

COMPOSE = Path(__file__).resolve().parents[3] / "compose"
_spec = importlib.util.spec_from_file_location(
    "render_realm", COMPOSE / "keycloak" / "render_realm.py"
)
assert _spec and _spec.loader
render_realm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(render_realm)
SOURCE = (COMPOSE / "keycloak" / "realm-bullm.json").read_text(encoding="utf-8")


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


@pytest.mark.parametrize("identity", ["clientId", "name", "alias"])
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


# --- a rendered realm (flows and authenticator configs) -------------------------------------------


def rendered(mfa: str) -> dict[str, Any]:
    return json.loads(  # type: ignore[no-any-return]
        render_realm.render(SOURCE, "https://portal.example.com", mfa)
    )


def as_keycloak_exports(node: Any) -> Any:
    """What a real export adds around the realm that was imported: generated ids, defaults, and its
    own ordering. Lists come back reversed, so a match by position cannot pass by accident."""
    if isinstance(node, dict):
        out = {k: as_keycloak_exports(v) for k, v in node.items()}
        out.setdefault("id", "generated-id")
        return out
    if isinstance(node, list):
        return [as_keycloak_exports(v) for v in reversed(node)]
    return node


def flow(realm: dict[str, Any], alias: str) -> dict[str, Any]:
    (found,) = [f for f in realm["authenticationFlows"] if f["alias"] == alias]
    flow_: dict[str, Any] = found
    return flow_


@pytest.mark.parametrize("mfa", ["admins", "all"])
def test_a_rendered_realm_round_trips_through_an_export(mfa: str) -> None:
    expected = rendered(mfa)
    assert expected["authenticationFlows"] and expected["authenticatorConfig"]
    assert_subset(expected, as_keycloak_exports(expected), "realm")


def test_the_admins_gate_keeps_its_two_role_conditions_apart() -> None:
    # two steps of one flow share an authenticator: the priority tells them apart
    gate = flow(rendered("admins"), "browser-mfa admins")["authenticationExecutions"]
    roles = [e for e in gate if e.get("authenticator") == "conditional-user-role"]
    assert len(roles) == 2 and len({e["priority"] for e in roles}) == 2


@pytest.mark.parametrize(
    "mutation",
    [
        "flow_missing",
        "flow_duplicate",
        "step_missing",
        "step_requirement",
        "step_config_binding",
        "config_missing",
        "config_changed",
        "config_duplicate",
    ],
)
def test_a_rendered_realm_export_that_lost_or_changed_a_flow_is_refused(mutation: str) -> None:
    expected = rendered("admins")
    actual = as_keycloak_exports(expected)
    flows = actual["authenticationFlows"]
    forms = next(f for f in flows if f["alias"] == "browser-mfa forms")
    gate = next(f for f in flows if f["alias"] == "browser-mfa admins")
    if mutation == "flow_missing":
        flows.remove(forms)
    elif mutation == "flow_duplicate":
        flows.append(deepcopy(forms))
    elif mutation == "step_missing":
        forms["authenticationExecutions"].pop()
    elif mutation == "step_requirement":
        forms["authenticationExecutions"][0]["requirement"] = "DISABLED"
    elif mutation == "step_config_binding":
        bound = [e for e in gate["authenticationExecutions"] if "authenticatorConfig" in e]
        assert bound
        bound[0]["authenticatorConfig"] = "other"
    elif mutation == "config_missing":
        actual["authenticatorConfig"].pop()
    elif mutation == "config_changed":
        actual["authenticatorConfig"][0]["config"] = {}
    else:
        actual["authenticatorConfig"].append(deepcopy(actual["authenticatorConfig"][0]))
    with pytest.raises(AssertionError):
        assert_subset(expected, actual, "realm")


def test_a_step_without_a_priority_has_no_identity() -> None:
    with pytest.raises(AssertionError, match="unsupported list identity"):
        assert_subset([{"authenticator": "auth-cookie"}], [{"authenticator": "auth-cookie"}], "x")


def test_keycloak_does_not_store_user_setup_allowed_on_a_step_and_only_there() -> None:
    expected = rendered("all")
    actual = as_keycloak_exports(expected)
    for f in actual["authenticationFlows"]:
        for step in f["authenticationExecutions"]:
            step["userSetupAllowed"] = False  # what the pinned Keycloak exports for every step
    assert any(
        step["userSetupAllowed"]
        for f in expected["authenticationFlows"]
        for step in f["authenticationExecutions"]
    )  # the rendered realm does ask for it
    assert_subset(expected, actual, "realm")
    with pytest.raises(AssertionError, match="userSetupAllowed"):
        assert_subset({"userSetupAllowed": True}, {"userSetupAllowed": False}, "realm.other")
