"""Realm export comparison shared by offline unit and live round-trip tests."""

import json
from typing import Any

# A list item of dicts is matched in the export by the first of these keys it carries.
# `alias` identifies authentication flows and authenticator configs (a rendered realm); it comes
# before `providerId`, which a flow carries too but which does not tell flows apart.
_IDENTITY = ("clientId", "name", "alias", "providerId")
# A flow execution has no key of its own: it is the step (an authenticator or a sub-flow) at a
# priority within its flow, and the flow is the list that holds it, so the pair is unique there.
_STEP = ("authenticator", "flowAlias")
# Keycloak 26.8 accepts `userSetupAllowed` on a flow step but does not store it: every exported step
# says false (seen on the pinned image). Whether a step enrols is its REQUIRED requirement, which is
# compared, so only this key, and only on a flow step, is left out.
_NOT_PERSISTED = ("userSetupAllowed",)


def _identity(item: dict[str, Any]) -> dict[str, Any] | None:
    """The key/value pairs that pick `item` out of its list in the export, or None."""
    for key in _IDENTITY:
        if key in item:
            return {key: item[key]}
    for key in _STEP:
        if key in item and "priority" in item:
            return {key: item[key], "priority": item["priority"]}
    return None


def assert_subset(expected: Any, actual: Any, path: str) -> None:
    """Every value in `expected` appears in `actual` (Keycloak adds ids and defaults on export)."""
    if path.endswith(".kc.user.profile.config"):
        assert isinstance(expected, list) and len(expected) == 1, path
        assert isinstance(actual, list) and len(actual) == 1, path
        assert json.loads(expected[0]) == json.loads(actual[0]), f"{path}: profile changed"
    elif isinstance(expected, dict):
        assert isinstance(actual, dict), path
        for key, value in expected.items():
            if key in _NOT_PERSISTED and ".authenticationExecutions[" in path:
                continue
            assert key in actual, f"{path}.{key} missing from export"
            assert_subset(value, actual[key], f"{path}.{key}")
    elif isinstance(expected, list):
        assert isinstance(actual, list), path
        for item in expected:
            if isinstance(item, dict):
                ident = _identity(item)
                assert ident is not None, f"{path}: unsupported list identity"
                match = [
                    a
                    for a in actual
                    if isinstance(a, dict) and all(a.get(k) == v for k, v in ident.items())
                ]
                label = ",".join(f"{k}={v}" for k, v in ident.items())
                assert len(match) == 1, f"{path}: expected one {label} in export"
                assert_subset(item, match[0], f"{path}[{label}]")
            else:
                assert item in actual, f"{path}: {item!r} missing from export"
    else:
        assert str(expected).lower() == str(actual).lower(), f"{path}: {expected!r} != {actual!r}"
