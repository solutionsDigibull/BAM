"""Offline existing-realm plan/update proof. No HTTP, Keycloak process or credentials.

Mirrors test_harden_auth_time_mapper.py's shape for the equivalent `email_verified` reconciliation
(#1564): `harden_realm.py` had a working `enforce_auth_time_mapper` but no equivalent for the
`email` client scope's `email verified` mapper, which `compose/keycloak/seed.sh`'s
`ensure_email_verified_mapper` (PR #1567) already reconciles for local dev only. This gives
staging/production the same safe, read-only-by-default reconciliation tool.
"""

import copy
from importlib import util
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
SPEC = util.spec_from_file_location(
    "email_verified_hardener", ROOT / "compose/keycloak/harden_realm.py"
)
assert SPEC is not None and SPEC.loader is not None
hardener = util.module_from_spec(SPEC)
SPEC.loader.exec_module(hardener)


class FakeAdmin:
    def __init__(self) -> None:
        self.scopes = [{"id": "email/id", "name": "email", "protocol": "openid-connect"}]
        self.mappers: list[dict[str, Any]] = [{"id": "sub-id", "name": "sub", "config": {}}]
        self.writes: list[tuple[str, str, Any]] = []

    def api(self, method: str, path: str, body: Any = None) -> Any:
        if method == "GET":
            return copy.deepcopy(self.scopes if path == "/client-scopes" else self.mappers)
        self.writes.append((method, path, copy.deepcopy(body)))
        if method == "POST":
            self.mappers.append({**copy.deepcopy(body), "id": "email-verified-id"})
        else:
            assert method == "PUT"
            self.mappers = [
                copy.deepcopy(body) if m["id"] == body["id"] else m for m in self.mappers
            ]
        return None


def test_email_verified_existing_realm_plan_has_no_writes() -> None:
    admin = FakeAdmin()
    plan = hardener.Plan(True)
    original = copy.deepcopy(admin.mappers)
    hardener.enforce_email_verified_mapper(admin, plan)
    assert plan.steps == ["add email_verified mapper to email client scope"]
    assert admin.mappers == original and admin.writes == []


def test_email_verified_apply_once_then_idempotent_preserves_sub() -> None:
    admin = FakeAdmin()
    hardener.enforce_email_verified_mapper(admin, hardener.Plan(False))
    assert admin.writes == [
        (
            "POST",
            "/client-scopes/email%2Fid/protocol-mappers/models",
            hardener.EMAIL_VERIFIED_MAPPER,
        )
    ]
    assert admin.mappers[0]["name"] == "sub"
    again = hardener.Plan(False)
    hardener.enforce_email_verified_mapper(admin, again)
    assert again.steps == [] and len(admin.writes) == 1
    assert admin.mappers[1]["config"] == {
        "user.attribute": "emailVerified",
        "claim.name": "email_verified",
        "jsonType.label": "boolean",
        "access.token.claim": "true",
        "id.token.claim": "true",
        "introspection.token.claim": "true",
    }


@pytest.mark.parametrize("key", list(hardener.EMAIL_VERIFIED_MAPPER["config"]))
def test_email_verified_drift_plan_and_update_preserve_unrelated_config(key: str) -> None:
    admin = FakeAdmin()
    mapper = {**copy.deepcopy(hardener.EMAIL_VERIFIED_MAPPER), "id": "ev/id", "metadata": "keep"}
    mapper["config"][key] = "wrong"
    mapper["config"]["unrelated"] = "keep"
    admin.mappers.append(mapper)
    hardener.enforce_email_verified_mapper(admin, hardener.Plan(True))
    assert admin.writes == []
    hardener.enforce_email_verified_mapper(admin, hardener.Plan(False))
    assert len(admin.writes) == 1 and admin.writes[0][:2] == (
        "PUT",
        "/client-scopes/email%2Fid/protocol-mappers/models/ev%2Fid",
    )
    assert admin.mappers[1]["config"][key] == hardener.EMAIL_VERIFIED_MAPPER["config"][key]
    assert admin.mappers[1]["metadata"] == "keep"
    assert admin.mappers[1]["config"]["unrelated"] == "keep"
    again = hardener.Plan(False)
    hardener.enforce_email_verified_mapper(admin, again)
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
def test_email_verified_ambiguous_or_foreign_objects_refuse_without_mutation(fault: str) -> None:
    admin = FakeAdmin()
    mapper = {**copy.deepcopy(hardener.EMAIL_VERIFIED_MAPPER), "id": "email-verified-id"}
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
    with pytest.raises(hardener.KeycloakError, match="email_verified mapper:"):
        hardener.enforce_email_verified_mapper(admin, hardener.Plan(False))
    assert admin.writes == []


def test_email_verified_missing_scope_warns_via_refusal_not_crash() -> None:
    """A client scope so far gone that `email` doesn't exist is refused (operator review), never a
    silent no-op and never an unhandled crash."""
    admin = FakeAdmin()
    admin.scopes = []
    plan = hardener.Plan(False)
    with pytest.raises(hardener.KeycloakError, match=r"email_verified mapper:.*email scope"):
        hardener.enforce_email_verified_mapper(admin, plan)
    assert admin.writes == []


def test_email_verified_cli_defaults_to_plan_and_requires_explicit_apply(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    admin = FakeAdmin()
    monkeypatch.setattr(hardener, "Admin", lambda *args: admin)
    monkeypatch.setenv("KEYCLOAK_ADMIN_PASSWORD", "synthetic-offline")
    monkeypatch.setattr(hardener, "apply", lambda *args: pytest.fail("unrelated hardening invoked"))
    monkeypatch.setattr(hardener, "enforce_smtp", lambda *args: pytest.fail("SMTP invoked"))
    args = ["--url", "https://offline.invalid", "--email-verified-only"]
    assert hardener.main(args) == 0
    assert "would add" in capsys.readouterr().out and admin.writes == []
    assert hardener.main([*args, "--apply-email-verified", "--dry-run"]) == 0
    assert admin.writes == []
    assert hardener.main([*args, "--apply-email-verified"]) == 0
    assert len(admin.writes) == 1
    assert hardener.main([*args, "--apply-email-verified"]) == 0
    assert len(admin.writes) == 1


@pytest.mark.parametrize(
    "extra",
    [
        ["--apply-email-verified"],
        ["--email-verified-only", "--rollback"],
        ["--auth-time-only", "--email-verified-only"],
    ],
)
def test_email_verified_cli_refuses_invalid_mode_before_admin_access(
    monkeypatch: pytest.MonkeyPatch, extra: list[str]
) -> None:
    monkeypatch.setattr(hardener, "Admin", lambda *args: pytest.fail("Admin constructed"))
    with pytest.raises(SystemExit) as caught:
        hardener.main(["--url", "https://offline.invalid", *extra])
    assert caught.value.code == 2
