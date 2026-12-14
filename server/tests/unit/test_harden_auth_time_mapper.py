"""Offline existing-realm plan/update proof. No HTTP, Keycloak process or credentials."""

import copy
from importlib import util
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
SPEC = util.spec_from_file_location("auth_time_hardener", ROOT / "compose/keycloak/harden_realm.py")
assert SPEC is not None and SPEC.loader is not None
hardener = util.module_from_spec(SPEC)
SPEC.loader.exec_module(hardener)


class FakeAdmin:
    def __init__(self) -> None:
        self.scopes = [{"id": "basic/id", "name": "basic", "protocol": "openid-connect"}]
        self.mappers: list[dict[str, Any]] = [{"id": "sub-id", "name": "sub", "config": {}}]
        self.writes: list[tuple[str, str, Any]] = []

    def api(self, method: str, path: str, body: Any = None) -> Any:
        if method == "GET":
            return copy.deepcopy(self.scopes if path == "/client-scopes" else self.mappers)
        self.writes.append((method, path, copy.deepcopy(body)))
        if method == "POST":
            self.mappers.append({**copy.deepcopy(body), "id": "auth-id"})
        else:
            assert method == "PUT"
            self.mappers = [
                copy.deepcopy(body) if m["id"] == body["id"] else m for m in self.mappers
            ]
        return None


def test_auth_time_existing_realm_plan_has_no_writes() -> None:
    admin = FakeAdmin()
    plan = hardener.Plan(True)
    original = copy.deepcopy(admin.mappers)
    hardener.enforce_auth_time_mapper(admin, plan)
    assert plan.steps == ["add signed auth_time mapper to basic client scope"]
    assert admin.mappers == original and admin.writes == []


def test_auth_time_apply_once_then_idempotent_preserves_sub() -> None:
    admin = FakeAdmin()
    hardener.enforce_auth_time_mapper(admin, hardener.Plan(False))
    assert admin.writes == [
        ("POST", "/client-scopes/basic%2Fid/protocol-mappers/models", hardener.AUTH_TIME_MAPPER)
    ]
    assert admin.mappers[0]["name"] == "sub"
    again = hardener.Plan(False)
    hardener.enforce_auth_time_mapper(admin, again)
    assert again.steps == [] and len(admin.writes) == 1
    assert admin.mappers[1]["config"] == {
        "user.session.note": "AUTH_TIME",
        "claim.name": "auth_time",
        "jsonType.label": "long",
        "access.token.claim": "true",
        "id.token.claim": "true",
        "introspection.token.claim": "true",
    }


@pytest.mark.parametrize("key", list(hardener.AUTH_TIME_MAPPER["config"]))
def test_auth_time_drift_plan_and_update_preserve_unrelated_config(key: str) -> None:
    admin = FakeAdmin()
    mapper = {**copy.deepcopy(hardener.AUTH_TIME_MAPPER), "id": "auth/id", "metadata": "keep"}
    mapper["config"][key] = "wrong"
    mapper["config"]["unrelated"] = "keep"
    admin.mappers.append(mapper)
    hardener.enforce_auth_time_mapper(admin, hardener.Plan(True))
    assert admin.writes == []
    hardener.enforce_auth_time_mapper(admin, hardener.Plan(False))
    assert len(admin.writes) == 1 and admin.writes[0][:2] == (
        "PUT",
        "/client-scopes/basic%2Fid/protocol-mappers/models/auth%2Fid",
    )
    assert admin.mappers[1]["config"][key] == hardener.AUTH_TIME_MAPPER["config"][key]
    assert admin.mappers[1]["metadata"] == "keep"
    assert admin.mappers[1]["config"]["unrelated"] == "keep"
    again = hardener.Plan(False)
    hardener.enforce_auth_time_mapper(admin, again)
    assert again.steps == []


@pytest.mark.parametrize(
    "fault",
    [
        "no-scope",
        "duplicate-scope",
        "wrong-protocol",
        "duplicate-mapper",
        "other-name-claim",
        "other-provider",
        "missing-id",
        "bad-config",
    ],
)
def test_auth_time_ambiguous_or_foreign_objects_refuse_without_mutation(fault: str) -> None:
    admin = FakeAdmin()
    mapper = {**copy.deepcopy(hardener.AUTH_TIME_MAPPER), "id": "auth-id"}
    admin.mappers.append(mapper)
    if fault == "no-scope":
        admin.scopes = []
    elif fault == "duplicate-scope":
        admin.scopes.append(dict(admin.scopes[0]))
    elif fault == "wrong-protocol":
        admin.scopes[0]["protocol"] = "saml"
    elif fault == "duplicate-mapper":
        admin.mappers.append(copy.deepcopy(mapper))
    elif fault == "other-name-claim":
        mapper["name"] = "foreign"
    elif fault == "other-provider":
        mapper["protocolMapper"] = "oidc-hardcoded-claim-mapper"
    elif fault == "missing-id":
        del mapper["id"]
        mapper["config"]["access.token.claim"] = "false"
    else:
        mapper["config"] = "bad"
    with pytest.raises(hardener.KeycloakError, match="auth_time mapper:"):
        hardener.enforce_auth_time_mapper(admin, hardener.Plan(False))
    assert admin.writes == []


def test_auth_time_cli_defaults_to_plan_and_requires_explicit_apply(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    admin = FakeAdmin()
    monkeypatch.setattr(hardener, "Admin", lambda *args: admin)
    monkeypatch.setenv("KEYCLOAK_ADMIN_PASSWORD", "synthetic-offline")
    monkeypatch.setattr(hardener, "apply", lambda *args: pytest.fail("unrelated hardening invoked"))
    monkeypatch.setattr(hardener, "enforce_smtp", lambda *args: pytest.fail("SMTP invoked"))
    args = ["--url", "https://offline.invalid", "--auth-time-only"]
    assert hardener.main(args) == 0
    assert "would add" in capsys.readouterr().out and admin.writes == []
    assert hardener.main([*args, "--apply-auth-time", "--dry-run"]) == 0
    assert admin.writes == []
    assert hardener.main([*args, "--apply-auth-time"]) == 0
    assert len(admin.writes) == 1
    assert hardener.main([*args, "--apply-auth-time"]) == 0
    assert len(admin.writes) == 1


@pytest.mark.parametrize("extra", [["--apply-auth-time"], ["--auth-time-only", "--rollback"]])
def test_auth_time_cli_refuses_invalid_mode_before_admin_access(
    monkeypatch: pytest.MonkeyPatch, extra: list[str]
) -> None:
    monkeypatch.setattr(hardener, "Admin", lambda *args: pytest.fail("Admin constructed"))
    with pytest.raises(SystemExit) as caught:
        hardener.main(["--url", "https://offline.invalid", *extra])
    assert caught.value.code == 2
