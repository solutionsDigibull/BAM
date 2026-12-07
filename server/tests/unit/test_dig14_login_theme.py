"""DIG-14: a deployed Keycloak shows the BuLLM sign-in page, not Keycloak's default one.

The theme directory is mounted by compose, and the local seed script set `loginTheme`, but a realm
rendered for a deployed environment never named it, so staging and production fell back to the
unbranded page. The renderer now sets it. The committed realm FILE stays free of it (test_719_t09:
the file is imported once and many tests pin its content)."""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
REALM = ROOT / "compose/keycloak/realm-bullm.json"
THEME = ROOT / "compose/keycloak/themes/bullm/login"


def _render() -> dict[str, object]:
    spec = importlib.util.spec_from_file_location(
        "render_realm", ROOT / "compose/keycloak/render_realm.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    rendered: dict[str, object] = json.loads(
        module.render(REALM.read_text(), "https://portal.example.com", "admins")
    )
    return rendered


def test_the_theme_the_renderer_selects_exists_and_the_realm_file_is_untouched() -> None:
    assert (THEME / "theme.properties").is_file() and (THEME / "template.ftl").is_file()
    assert "loginTheme" not in json.loads(REALM.read_text())


def test_a_realm_rendered_for_a_deployed_environment_keeps_the_login_theme() -> None:
    assert _render()["loginTheme"] == "bullm"
