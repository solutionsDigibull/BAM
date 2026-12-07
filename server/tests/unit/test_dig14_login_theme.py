"""DIG-14: a deployed Keycloak shows the BuLLM sign-in page, not Keycloak's default one.

The theme directory is mounted by compose, and the local seed script set `loginTheme`, but a realm
rendered for a deployed environment never named it, so staging and production fell back to the
unbranded page. The realm file now names it, and rendering keeps it."""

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


def test_the_committed_realm_names_the_bullm_login_theme_and_the_theme_exists() -> None:
    assert json.loads(REALM.read_text())["loginTheme"] == "bullm"
    assert (THEME / "theme.properties").is_file() and (THEME / "template.ftl").is_file()


def test_a_realm_rendered_for_a_deployed_environment_keeps_the_login_theme() -> None:
    assert _render()["loginTheme"] == "bullm"
