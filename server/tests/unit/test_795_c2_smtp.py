"""#795 phase C2, item 8: a deployed realm's mail server comes from SBAM_SMTP_* on the operator's
host, on a fresh realm (render_realm.py) and on an existing one (harden_realm.py, re-run safe).
With no mail server, self-service password reset is off; the SMTP password never reaches a file."""

import json
from typing import Any

import pytest
from test_795_c_realm_tokens import DEPLOYED, REALM_TEXT, FakeAdmin, harden_realm, render_realm

ENV = {
    "SBAM_SMTP_HOST": "smtp.example.com",
    "SBAM_SMTP_FROM": "no-reply@example.com",
    "SBAM_SMTP_USER": "mailer",
}
BLOCK = {
    "host": "smtp.example.com",
    "port": "587",
    "from": "no-reply@example.com",
    "fromDisplayName": "SBAM",
    "starttls": "true",
    "ssl": "false",
    "auth": "true",
    "user": "mailer",
}
SECRET = "s3cret-smtp-password"  # noqa: S105 - a test value


class MaskingAdmin(FakeAdmin):
    """Keycloak returns a stored SMTP password masked, never as it is."""

    def api(self, method: str, path: str, body: Any = None) -> Any:
        got = super().api(method, path, body)
        if method == "GET" and path == "" and (got.get("smtpServer") or {}).get("password"):
            got["smtpServer"]["password"] = "**********"  # noqa: S105 - Keycloak's mask
        return got


def test_795_c_t14_a_fresh_deployed_realm_gets_the_mail_server_but_never_its_password() -> None:
    without = json.loads(render_realm.render(REALM_TEXT, DEPLOYED))
    assert "smtpServer" not in without and without["resetPasswordAllowed"] is False

    text = render_realm.render(
        REALM_TEXT, DEPLOYED, smtp=render_realm.smtp_server({**ENV, "SBAM_SMTP_PASSWORD": SECRET})
    )
    rendered = json.loads(text)
    assert rendered["smtpServer"] == BLOCK
    assert rendered["resetPasswordAllowed"] is True
    assert SECRET not in text  # the rendered file is world-readable


def test_795_c_t15_the_smtp_env_is_read_with_safe_defaults_and_checked() -> None:
    assert render_realm.smtp_server({}) is None
    assert render_realm.smtp_server({"SBAM_SMTP_HOST": "  "}) is None
    assert render_realm.smtp_server(ENV) == BLOCK
    anonymous = render_realm.smtp_server(
        {**ENV, "SBAM_SMTP_USER": "", "SBAM_SMTP_PORT": "465", "SBAM_SMTP_SSL": "TRUE"}
    )
    assert anonymous == {
        **{k: v for k, v in BLOCK.items() if k != "user"},
        "port": "465",
        "ssl": "true",
        "auth": "false",
    }
    for bad in (
        {"SBAM_SMTP_PORT": "smtp"},
        {"SBAM_SMTP_PORT": "70000"},
        {"SBAM_SMTP_FROM": ""},
        {"SBAM_SMTP_STARTTLS": "yes"},
    ):
        with pytest.raises(ValueError):
            render_realm.smtp_server({**ENV, **bad})


def test_795_c_t16_harden_sets_the_mail_server_on_an_existing_realm_once() -> None:
    smtp = render_realm.smtp_server(ENV)
    for existing in ({}, {"smtpServer": {**BLOCK, "host": "old.example.com"}}):
        kc = MaskingAdmin({"realm": "bullm", **existing})
        plan = harden_realm.Plan(dry_run=False)
        harden_realm.enforce_smtp(kc, plan, smtp, SECRET)
        assert kc.realm["smtpServer"] == {**BLOCK, "password": SECRET}
        assert kc.writes == ["PUT realm"]

        again = harden_realm.Plan(dry_run=False)
        harden_realm.enforce_smtp(kc, again, smtp, SECRET)  # masked password, same block
        assert again.steps == [] and kc.writes == ["PUT realm"]

        rotated = harden_realm.Plan(dry_run=False)
        rotated_secret = SECRET + "-rotated"
        harden_realm.enforce_smtp(kc, rotated, smtp, rotated_secret, password_changed=True)
        assert kc.realm["smtpServer"]["password"] == rotated_secret
        assert len(kc.writes) == 2


def test_795_c_t17_harden_refuses_a_user_without_a_password_and_leaves_no_smtp_alone() -> None:
    kc = MaskingAdmin({"realm": "bullm"})
    with pytest.raises(harden_realm.KeycloakError, match="SBAM_SMTP_PASSWORD"):
        harden_realm.enforce_smtp(kc, harden_realm.Plan(False), render_realm.smtp_server(ENV), None)
    harden_realm.enforce_smtp(kc, harden_realm.Plan(False), None, None)
    assert kc.writes == []


@pytest.mark.parametrize("configured", [True, False])
def test_795_c_t18_reset_follows_the_mail_server_on_an_existing_realm(configured: bool) -> None:
    kc = FakeAdmin({"realm": "bullm", "resetPasswordAllowed": not configured})
    harden_realm.enforce_realm_flags(kc, harden_realm.Plan(False), smtp_configured=configured)
    assert kc.realm["resetPasswordAllowed"] is configured


def test_795_c_t19_main_without_smtp_keeps_reset_off_and_says_why(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    kc = MaskingAdmin({"realm": "bullm", "resetPasswordAllowed": True})
    monkeypatch.setattr(harden_realm, "Admin", lambda *a: kc)
    monkeypatch.setattr(harden_realm, "apply", lambda *a: None)
    monkeypatch.setattr(
        harden_realm, "enforce_acr", lambda *a: None
    )  # tests/unit/test_harden_realm_acr_gate.py
    monkeypatch.setenv("KEYCLOAK_ADMIN_PASSWORD", "test")
    for name in (*ENV, "SBAM_SMTP_PASSWORD", "SBAM_PORTAL_HOST"):
        monkeypatch.delenv(name, raising=False)

    assert harden_realm.main(["--url", "http://kc.test", "--blacklist-mounted"]) == 0
    assert kc.realm["resetPasswordAllowed"] is False and "smtpServer" not in kc.realm
    assert "SBAM_SMTP_HOST is not set" in capsys.readouterr().err

    for name, value in {**ENV, "SBAM_SMTP_PASSWORD": SECRET}.items():
        monkeypatch.setenv(name, value)
    assert harden_realm.main(["--url", "http://kc.test", "--blacklist-mounted"]) == 0
    assert kc.realm["resetPasswordAllowed"] is True
    assert kc.realm["smtpServer"]["host"] == "smtp.example.com"
    assert SECRET not in capsys.readouterr().out  # the plan names the server, never the password
