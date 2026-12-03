"""Realm export comparison shared by offline unit and live round-trip tests."""

import json
from typing import Any

_IDENTITY = ("clientId", "name", "providerId")


def assert_subset(expected: Any, actual: Any, path: str) -> None:
    """Every value in `expected` appears in `actual` (Keycloak adds ids and defaults on export)."""
    if path.endswith(".kc.user.profile.config"):
        assert isinstance(expected, list) and len(expected) == 1, path
        assert isinstance(actual, list) and len(actual) == 1, path
        assert json.loads(expected[0]) == json.loads(actual[0]), f"{path}: profile changed"
    elif isinstance(expected, dict):
        assert isinstance(actual, dict), path
        for key, value in expected.items():
            assert key in actual, f"{path}.{key} missing from export"
            assert_subset(value, actual[key], f"{path}.{key}")
    elif isinstance(expected, list):
        assert isinstance(actual, list), path
        for item in expected:
            if isinstance(item, dict):
                ident = next((k for k in _IDENTITY if k in item), None)
                assert ident is not None, f"{path}: unsupported list identity"
                match = [a for a in actual if isinstance(a, dict) and a.get(ident) == item[ident]]
                assert len(match) == 1, f"{path}: expected one {ident}={item[ident]} in export"
                assert_subset(item, match[0], f"{path}[{item[ident]}]")
            else:
                assert item in actual, f"{path}: {item!r} missing from export"
    else:
        assert str(expected).lower() == str(actual).lower(), f"{path}: {expected!r} != {actual!r}"
