"""#1477 (DIG-14): harden_realm.py sets the BuLLM login theme on a deployed realm.

The realm file has no loginTheme (it is imported once and pinned by tests), and only the local
seed set it, so the test server's sign-in page showed Keycloak's default look. The step is
idempotent, shows in a dry run, and never points a realm at a theme the server does not have.
"""

from typing import Any

import pytest
from test_795_c_realm_tokens import FakeAdmin, harden_realm


class ThemeAdmin(FakeAdmin):
    def __init__(self, realm: dict[str, Any], installed: set[str]) -> None:
        super().__init__(realm)
        self.installed = installed

    def login_themes(self) -> set[str]:
        return self.installed


@pytest.mark.parametrize("before", [{}, {"loginTheme": "keycloak.v2"}])
def test_1477_t01_the_realm_gets_the_bullm_login_theme(before: dict[str, Any]) -> None:
    kc = ThemeAdmin({"realm": "bullm", "verifyEmail": False, **before}, {"keycloak.v2", "bullm"})
    plan = harden_realm.Plan(False)
    harden_realm.enforce_login_theme(kc, plan)
    assert kc.realm["loginTheme"] == "bullm"
    assert kc.realm["verifyEmail"] is False  # the rest of the realm is kept
    assert kc.writes == ["PUT realm"]
    assert plan.steps == ["set loginTheme=bullm"]


def test_1477_t02_a_realm_already_on_it_is_left_alone() -> None:
    kc = ThemeAdmin({"realm": "bullm", "loginTheme": "bullm"}, {"keycloak.v2", "bullm"})
    plan = harden_realm.Plan(False)
    harden_realm.enforce_login_theme(kc, plan)
    assert kc.writes == [] and plan.steps == []


def test_1477_t03_a_dry_run_says_so_and_writes_nothing() -> None:
    kc = ThemeAdmin({"realm": "bullm"}, {"keycloak.v2", "bullm"})
    plan = harden_realm.Plan(True)
    harden_realm.enforce_login_theme(kc, plan)
    assert plan.steps == ["set loginTheme=bullm"]
    assert kc.writes == [] and "loginTheme" not in kc.realm


def test_1477_a_server_without_the_theme_is_not_pointed_at_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    kc = ThemeAdmin({"realm": "bullm"}, {"keycloak.v2"})
    plan = harden_realm.Plan(False)
    harden_realm.enforce_login_theme(kc, plan)
    assert kc.writes == [] and plan.steps == []
    assert "login theme 'bullm' is not installed" in capsys.readouterr().err


def test_1477_main_runs_the_step(monkeypatch: pytest.MonkeyPatch) -> None:
    kc = ThemeAdmin({"realm": "bullm"}, {"keycloak.v2", "bullm"})
    monkeypatch.setattr(harden_realm, "Admin", lambda *a: kc)
    monkeypatch.setattr(harden_realm, "apply", lambda *a: None)
    monkeypatch.setattr(
        harden_realm, "enforce_acr", lambda *a: None
    )  # tests/unit/test_harden_realm_acr_gate.py
    monkeypatch.setenv("KEYCLOAK_ADMIN_PASSWORD", "test")
    monkeypatch.delenv("SBAM_SMTP_HOST", raising=False)
    monkeypatch.delenv("SBAM_PORTAL_HOST", raising=False)
    assert harden_realm.main(["--url", "http://kc.test", "--blacklist-mounted"]) == 0
    assert kc.realm["loginTheme"] == "bullm"
