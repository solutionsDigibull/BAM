"""Audit event types and the opt-in WebAuthn policy: on a fresh realm (the realm file, rendered for
a deploy) and on an existing one (harden_realm.py: idempotent, only what was asked for).

Whether a real Keycloak accepts the WebAuthn settings and a real authenticator still signs in under
them is NOT checked here: that needs tests/integration/test_a18c_webauthn.py against a live stack,
which is why the WebAuthn policy is opt-in (`--webauthn-uv`) and off by default.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from sbam_api.identity.keycloak_events import EVENT_TYPES
from test_795_c_realm_tokens import (
    DEPLOYED,
    REALM_TEXT,
    harden_realm,
    render_realm,
)

WANTED_EVENTS = {"UPDATE_PROFILE", "UPDATE_EMAIL", "SEND_RESET_PASSWORD", "VERIFY_EMAIL"}
POLICY = {
    "webAuthnPolicyUserVerificationRequirement": "required",
    "webAuthnPolicyRpEntityName": "BuLLM",
}


class FakeKeycloak:
    """The realm and events-config admin calls of the two enforce steps, in memory."""

    def __init__(self, realm: dict[str, Any], events: list[str] | None = None) -> None:
        self.realm = realm
        self.events_config: dict[str, Any] = {
            "eventsEnabled": True,
            "eventsListeners": ["jboss-logging"],
            "enabledEventTypes": list(events or []),
            "adminEventsEnabled": True,
        }
        self.writes: list[str] = []

    def api(self, method: str, path: str, body: Any = None) -> Any:
        target = self.realm if path == "" else self.events_config
        assert path in ("", "/events/config"), path
        if method == "GET":
            return json.loads(json.dumps(target))
        assert method == "PUT"
        self.writes.append(f"PUT {path or 'realm'}")
        if path == "":
            self.realm = body
        else:
            self.events_config = body
        return None


# --- audit event types ----------------------------------------------------------------------------


def test_the_realm_file_audits_profile_email_and_reset_changes_without_dropping_any() -> None:
    types = json.loads(REALM_TEXT)["enabledEventTypes"]
    assert WANTED_EVENTS | {"CLIENT_LOGIN_ERROR"} <= set(types)
    assert len(types) == len(set(types))  # no duplicates
    assert {"LOGIN_ERROR", "UPDATE_PASSWORD", "REMOVE_TOTP", "UPDATE_CREDENTIAL"} <= set(types)
    # whatever BAM copies into its audit log is recorded by Keycloak in the first place
    assert set(EVENT_TYPES) <= set(types)
    assert render_realm.audit_event_types() == types


def test_enforce_audit_events_adds_only_what_is_missing_and_keeps_the_rest() -> None:
    kc = FakeKeycloak({}, ["LOGIN_ERROR", "SOMETHING_ELSE_THE_OPERATOR_ADDED"])
    plan = harden_realm.Plan(dry_run=False)
    harden_realm.enforce_audit_events(kc, plan)
    got = kc.events_config["enabledEventTypes"]
    assert got[:2] == ["LOGIN_ERROR", "SOMETHING_ELSE_THE_OPERATOR_ADDED"]
    assert set(got) == set(render_realm.audit_event_types()) | {"SOMETHING_ELSE_THE_OPERATOR_ADDED"}
    assert len(got) == len(set(got))
    assert kc.events_config["eventsListeners"] == ["jboss-logging"]  # the rest of the config stays
    assert kc.events_config["adminEventsEnabled"] is True
    assert len(plan.steps) == 1 and "UPDATE_PROFILE" in plan.steps[0]


def test_enforce_audit_events_is_idempotent_and_a_dry_run_changes_nothing() -> None:
    kc = FakeKeycloak({}, ["LOGIN_ERROR"])
    harden_realm.enforce_audit_events(kc, harden_realm.Plan(dry_run=True))
    assert kc.writes == [] and kc.events_config["enabledEventTypes"] == ["LOGIN_ERROR"]
    harden_realm.enforce_audit_events(kc, harden_realm.Plan(dry_run=False))
    assert kc.writes == ["PUT /events/config"]
    again = harden_realm.Plan(dry_run=False)
    harden_realm.enforce_audit_events(kc, again)
    assert kc.writes == ["PUT /events/config"] and again.steps == []


def test_a_realm_that_records_every_event_type_is_not_narrowed() -> None:
    kc = FakeKeycloak({}, [])  # Keycloak: an empty list records all types
    plan = harden_realm.Plan(dry_run=False)
    harden_realm.enforce_audit_events(kc, plan)
    assert kc.writes == [] and plan.steps == []


# --- WebAuthn policy: opt-in ----------------------------------------------------------------------


def policy_keys(realm: dict[str, Any]) -> set[str]:
    return {k for k in realm if k.startswith("webAuthnPolicy")}


def test_the_committed_realm_and_every_default_render_leave_the_webauthn_policy_alone() -> None:
    assert policy_keys(json.loads(REALM_TEXT)) == set()
    for mfa in ("admins", "all", "off"):
        assert policy_keys(json.loads(render_realm.render(REALM_TEXT, DEPLOYED, mfa))) == set()


@pytest.mark.parametrize("mfa", ["admins", "all"])
def test_the_opt_in_render_requires_user_verification_and_names_the_relying_party(mfa: str) -> None:
    realm = json.loads(render_realm.render(REALM_TEXT, DEPLOYED, mfa, webauthn_uv=True))
    assert {k: realm[k] for k in policy_keys(realm)} == POLICY
    assert render_realm.WEBAUTHN_POLICY == POLICY
    assert "webAuthnPolicyRpId" not in realm  # follows the deploy hostname


def test_the_opt_in_render_does_nothing_where_no_second_factor_is_asked() -> None:
    realm = json.loads(render_realm.render(REALM_TEXT, DEPLOYED, "off", webauthn_uv=True))
    assert policy_keys(realm) == set()


def test_the_render_cli_flag_is_off_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SBAM_SMTP_HOST", raising=False)
    plain, opted = tmp_path / "plain.json", tmp_path / "opted.json"
    base = ["--origin", DEPLOYED]
    assert render_realm.main([*base, "--out", str(plain)]) == 0
    assert render_realm.main([*base, "--out", str(opted), "--webauthn-uv"]) == 0
    assert policy_keys(json.loads(plain.read_text())) == set()
    assert policy_keys(json.loads(opted.read_text())) == set(POLICY)


def test_enforce_webauthn_policy_converges_an_existing_realm_and_is_idempotent() -> None:
    kc = FakeKeycloak({"realm": "bullm", "webAuthnPolicyRpEntityName": "keycloak", "x": 1})
    plan = harden_realm.Plan(dry_run=False)
    harden_realm.enforce_webauthn_policy(kc, plan)
    assert kc.realm == {"realm": "bullm", "x": 1, **POLICY}  # nothing else in the realm is touched
    assert len(plan.steps) == 1
    again = harden_realm.Plan(dry_run=False)
    harden_realm.enforce_webauthn_policy(kc, again)
    assert kc.writes == ["PUT realm"] and again.steps == []


def test_enforce_webauthn_policy_only_sets_what_differs_and_dry_run_writes_nothing() -> None:
    kc = FakeKeycloak({"webAuthnPolicyRpEntityName": "BuLLM"})
    plan = harden_realm.Plan(dry_run=True)
    harden_realm.enforce_webauthn_policy(kc, plan)
    assert kc.writes == [] and len(plan.steps) == 1
    assert "UserVerificationRequirement=required" in plan.steps[0]
    assert "RpEntityName" not in plan.steps[0]


def run_main(
    monkeypatch: pytest.MonkeyPatch, kc: FakeKeycloak, *args: str
) -> tuple[int, FakeKeycloak]:
    monkeypatch.setattr(harden_realm, "Admin", lambda *a: kc)
    monkeypatch.setattr(harden_realm, "apply", lambda *a: None)  # the MFA flows: tested elsewhere
    monkeypatch.setattr(
        harden_realm, "enforce_acr", lambda *a: None
    )  # tests/unit/test_harden_realm_acr_gate.py
    monkeypatch.setattr(harden_realm, "enforce_login_theme", lambda *a: None)
    monkeypatch.setattr(harden_realm, "enforce_account_theme", lambda *a: None)
    monkeypatch.setattr(harden_realm, "strip_offline_access", lambda *a: None)
    monkeypatch.setenv("KEYCLOAK_ADMIN_PASSWORD", "test")
    monkeypatch.delenv("SBAM_PORTAL_HOST", raising=False)
    monkeypatch.delenv("SBAM_SMTP_HOST", raising=False)
    code = harden_realm.main(["--url", "http://kc.test", *args])
    return code, kc


def fresh() -> FakeKeycloak:
    return FakeKeycloak({"realm": "bullm", "verifyEmail": False}, ["LOGIN_ERROR"])


def test_harden_main_does_not_touch_the_webauthn_policy_unless_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code, kc = run_main(monkeypatch, fresh(), "--blacklist-mounted")
    assert code == 0 and policy_keys(kc.realm) == set()
    assert "PUT /events/config" in kc.writes  # the audit types do converge by default


@pytest.mark.parametrize("mfa", ["all", "admins"])
def test_harden_main_applies_the_policy_with_the_flag(
    monkeypatch: pytest.MonkeyPatch, mfa: str
) -> None:
    code, kc = run_main(monkeypatch, fresh(), "--blacklist-mounted", "--mfa", mfa, "--webauthn-uv")
    assert code == 0 and {k: kc.realm[k] for k in policy_keys(kc.realm)} == POLICY


def test_harden_main_skips_the_policy_for_mfa_off_rollback_and_dry_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, off = run_main(monkeypatch, fresh(), "--blacklist-mounted", "--mfa", "off", "--webauthn-uv")
    assert policy_keys(off.realm) == set()
    _, rolled = run_main(monkeypatch, fresh(), "--rollback", "--webauthn-uv")
    assert policy_keys(rolled.realm) == set() and rolled.writes == []
    _, dry = run_main(monkeypatch, fresh(), "--blacklist-mounted", "--webauthn-uv", "--dry-run")
    assert policy_keys(dry.realm) == set()
