"""The BuLLM account-console theme (accountTheme): the Account Console v3
(`/realms/bullm/account/*`, publicly reverse-proxied) shows BuLLM branding, not Keycloak's default
look. Same shape as the login theme (#719/#1477): a theme folder mounted by compose, selected by
the local seed and by a rendered or hardened realm. The committed realm FILE stays free of it, same
reason as the login theme (test_719_t09): it is imported once and many tests pin its content.
"""

import importlib.util
import json
import re
from pathlib import Path
from typing import Any

import pytest
from test_795_c_realm_tokens import FakeAdmin, harden_realm

ROOT = Path(__file__).resolve().parents[3]
COMPOSE = ROOT / "compose"
THEME = COMPOSE / "keycloak" / "themes" / "bullm" / "account"
REALM = COMPOSE / "keycloak" / "realm-bullm.json"
SEED = COMPOSE / "keycloak" / "seed.sh"


def _render() -> dict[str, Any]:
    spec = importlib.util.spec_from_file_location(
        "render_realm", COMPOSE / "keycloak" / "render_realm.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rendered: dict[str, Any] = json.loads(
        module.render(REALM.read_text(), "https://portal.example.com", "admins")
    )
    return rendered


def test_the_theme_extends_keycloak_v3_so_every_page_keeps_working() -> None:
    props = (THEME / "theme.properties").read_text(encoding="utf-8")
    assert re.search(r"^parent=keycloak\.v3$", props, re.MULTILINE)
    assert "css/bullm.css" in props
    assert (THEME / "resources" / "css" / "bullm.css").is_file()


def test_a_realm_rendered_for_a_deployed_environment_gets_the_account_theme() -> None:
    assert _render()["accountTheme"] == "bullm"


def test_the_realm_file_is_not_changed_by_the_theme() -> None:
    assert "accountTheme" not in json.loads(REALM.read_text())


def test_the_seed_sets_the_account_theme() -> None:
    seed = SEED.read_text(encoding="utf-8")
    assert "accountTheme=bullm" in seed


class ThemeAdmin(FakeAdmin):
    def __init__(self, realm: dict[str, Any], installed: set[str]) -> None:
        super().__init__(realm)
        self.installed = installed

    def account_themes(self) -> set[str]:
        return self.installed


@pytest.mark.parametrize("before", [{}, {"accountTheme": "keycloak.v3"}])
def test_t01_the_realm_gets_the_bullm_account_theme(before: dict[str, Any]) -> None:
    kc = ThemeAdmin({"realm": "bullm", "verifyEmail": False, **before}, {"keycloak.v3", "bullm"})
    plan = harden_realm.Plan(False)
    harden_realm.enforce_account_theme(kc, plan)
    assert kc.realm["accountTheme"] == "bullm"
    assert kc.realm["verifyEmail"] is False  # the rest of the realm is kept
    assert kc.writes == ["PUT realm"]
    assert plan.steps == ["set accountTheme=bullm"]


def test_t02_a_realm_already_on_it_is_left_alone() -> None:
    kc = ThemeAdmin({"realm": "bullm", "accountTheme": "bullm"}, {"keycloak.v3", "bullm"})
    plan = harden_realm.Plan(False)
    harden_realm.enforce_account_theme(kc, plan)
    assert kc.writes == [] and plan.steps == []


def test_t03_a_dry_run_says_so_and_writes_nothing() -> None:
    kc = ThemeAdmin({"realm": "bullm"}, {"keycloak.v3", "bullm"})
    plan = harden_realm.Plan(True)
    harden_realm.enforce_account_theme(kc, plan)
    assert plan.steps == ["set accountTheme=bullm"]
    assert kc.writes == [] and "accountTheme" not in kc.realm


def test_a_server_without_the_theme_is_not_pointed_at_it(
    capsys: pytest.CaptureFixture[str],
) -> None:
    kc = ThemeAdmin({"realm": "bullm"}, {"keycloak.v3"})
    plan = harden_realm.Plan(False)
    harden_realm.enforce_account_theme(kc, plan)
    assert kc.writes == [] and plan.steps == []
    assert "account theme 'bullm' is not installed" in capsys.readouterr().err


def test_main_runs_the_step(monkeypatch: pytest.MonkeyPatch) -> None:
    kc = ThemeAdmin({"realm": "bullm"}, {"keycloak.v3", "bullm"})
    monkeypatch.setattr(harden_realm, "Admin", lambda *a: kc)
    monkeypatch.setattr(harden_realm, "apply", lambda *a: None)
    monkeypatch.setattr(harden_realm, "enforce_acr", lambda *a: None)
    monkeypatch.setenv("KEYCLOAK_ADMIN_PASSWORD", "test")
    monkeypatch.delenv("SBAM_SMTP_HOST", raising=False)
    monkeypatch.delenv("SBAM_PORTAL_HOST", raising=False)
    assert harden_realm.main(["--url", "http://kc.test", "--blacklist-mounted"]) == 0
    assert kc.realm["loginTheme"] == "bullm"
    assert kc.realm["accountTheme"] == "bullm"
