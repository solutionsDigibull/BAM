"""E-SMTP.1 (ADR 0048): no invitation response can carry the token or its hash.

The raw token appears only in the email link and in `InvitationAccept` (write-only). The generated
JSON Schema of every response model is walked: a property whose name holds `token`, `hash`, `secret`
or `password` fails the test. The one request that carries the token marks it write-only.
"""

from typing import Any

import pytest
from pydantic import BaseModel
from sbam_contracts.invitations import (
    RESPONSE_MODELS,
    InvitationAccept,
    InvitationState,
)

FORBIDDEN = ("token", "hash", "secret", "password")


def _properties(schema: dict[str, Any], path: str = "") -> list[tuple[str, dict[str, Any]]]:
    found: list[tuple[str, dict[str, Any]]] = []
    for name, sub in (schema.get("properties") or {}).items():
        found.append((f"{path}.{name}", sub))
        found += _properties(sub, f"{path}.{name}")
    for key in ("items", "additionalProperties"):
        sub = schema.get(key)
        if isinstance(sub, dict):
            found += _properties(sub, path)
    for sub in schema.get("$defs", {}).values():
        found += _properties(sub, path)
    return found


@pytest.mark.parametrize("model", RESPONSE_MODELS, ids=lambda m: m.__name__)
def test_esmtp1_t01_no_response_property_can_hold_a_token(model: type[BaseModel]) -> None:
    offenders = [
        path
        for path, _ in _properties(model.model_json_schema())
        if any(word in path.rsplit(".", 1)[-1].lower() for word in FORBIDDEN)
    ]
    assert offenders == [], f"{model.__name__} exposes {offenders}"


def test_esmtp1_t02_the_walker_has_teeth() -> None:
    class Leaky(BaseModel):
        token_hash: str

    offenders = [
        path
        for path, _ in _properties(Leaky.model_json_schema())
        if any(word in path.rsplit(".", 1)[-1].lower() for word in FORBIDDEN)
    ]
    assert offenders == [".token_hash"]


def test_esmtp1_t03_accept_token_is_write_only() -> None:
    token = InvitationAccept.model_json_schema()["properties"]["token"]
    assert token.get("writeOnly") is True


def test_esmtp1_t04_states_are_the_four_expected() -> None:
    assert {s.value for s in InvitationState} == {"PENDING", "ACCEPTED", "EXPIRED", "REVOKED"}
