"""#719: the BuLLM login theme is mounted into Keycloak and keeps every page section Keycloak
fills in; the local seed switches the realm to it, and to one form for email and password."""

import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
COMPOSE = ROOT / "compose"
THEME = COMPOSE / "keycloak" / "themes" / "bullm" / "login"
SEED = COMPOSE / "keycloak" / "seed.sh"


class ComposeLoader(yaml.SafeLoader):
    """Compose's own tags read as the value they wrap."""


ComposeLoader.add_constructor("!reset", lambda loader, node: None)
ComposeLoader.add_constructor("!override", lambda loader, node: None)


def test_719_t01_the_theme_folder_is_mounted_read_only_into_keycloak() -> None:
    text = (COMPOSE / "compose.yaml").read_text(encoding="utf-8")
    document = yaml.load(text, Loader=ComposeLoader)  # noqa: S506 - SafeLoader plus Compose's tags
    volumes = document["services"]["keycloak"]["volumes"]
    assert "./keycloak/themes/bullm:/opt/keycloak/themes/bullm:ro" in volumes


def test_719_t02_the_theme_extends_keycloak_v2_so_every_page_keeps_working() -> None:
    props = (THEME / "theme.properties").read_text(encoding="utf-8")
    assert re.search(r"^parent=keycloak\.v2$", props, re.MULTILINE)
    assert "css/bullm.css" in props


def test_719_t03_the_page_shell_keeps_every_section_keycloak_fills_in() -> None:
    template = (THEME / "template.ftl").read_text(encoding="utf-8")
    for section in ("header", "form", "info", "socialProviders", "show-username"):
        assert f'<#nested "{section}">' in template, section
    assert "<#macro registrationLayout" in template
    # the messages, the language picker and the try-another-way link are Keycloak's, not ours
    assert "message.summary" in template and "locale.supported" in template
    assert "showTryAnotherWayLink" in template


def test_719_t04_the_card_carries_the_artwork_and_the_wordmark_that_ship_with_the_theme() -> None:
    template = (THEME / "template.ftl").read_text(encoding="utf-8")
    for image in ("bull-panel.png", "bullm-wordmark-dark.png", "bullm-wordmark-light.png"):
        assert f"img/{image}" in template, image
        assert (THEME / "resources" / "img" / image).is_file(), image
    assert (THEME / "resources" / "css" / "bullm.css").is_file()


def test_719_t05_the_panel_claims_only_what_sbam_does_today() -> None:
    template = (THEME / "template.ftl").read_text(encoding="utf-8").lower()
    assert "staging" not in template and "deploy" not in template


def test_719_t06_the_welcome_title_replaces_the_default_one() -> None:
    messages = (THEME / "messages" / "messages_en.properties").read_text(encoding="utf-8")
    assert "loginAccountTitle=Welcome back" in messages


def test_719_t07_the_seed_sets_the_theme_and_keeps_the_organization_step_on() -> None:
    # DIG-8: the "Organization Identity-First Login" step is what asks a member of two
    # organisations which tenant to work in, so the seed keeps it on (it used to switch it off)
    seed = SEED.read_text(encoding="utf-8")
    assert "loginTheme=bullm" in seed
    assert "authentication/flows/browser/executions" in seed
    assert '\\"requirement\\":\\"ALTERNATIVE' in seed
    assert '\\"requirement\\":\\"DISABLED' not in seed
    assert ",Organization,0$" in seed  # the one step; tenants stay Keycloak Organizations
    assert b"\r\n" not in SEED.read_bytes(), "the seed runs under bash in a container: LF only"


@pytest.mark.skipif(sys.platform == "win32", reason="no bash on a Windows host; Linux CI runs it")
def test_719_t08_the_seed_script_is_valid_bash() -> None:
    # fixed argv, our own script, no shell: `bash -n` only parses it
    result = subprocess.run(  # noqa: S603
        ["bash", "-n", str(SEED)],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_719_t09_the_realm_file_is_not_changed_by_the_theme() -> None:
    # the realm is imported once and many tests pin its content; the theme reaches a realm through
    # the seed locally and through the realm settings in staging and production
    realm = (COMPOSE / "keycloak" / "realm-bullm.json").read_text(encoding="utf-8")
    assert "loginTheme" not in realm


def test_1282_the_sign_in_password_input_is_required_and_only_field_ftl_is_overridden() -> None:
    # keycloak.v2's field.password puts `required` only on the label (an asterisk), never on the
    # <input>; the copied field.ftl adds it for the sign-in password (combined and two-step pages)
    field = (THEME / "field.ftl").read_text(encoding="utf-8")
    start = field.index("<#macro password")
    password = field[start : field.index("</#macro>", start)]
    (line,) = [x for x in password.splitlines() if 'type="password"' in x]
    assert '<#if required || autocomplete == "current-password">required</#if>' in line
    assert 'autocomplete="${autocomplete}"' in line
    # the login pages themselves stay keycloak.v2's own
    assert not (THEME / "login.ftl").exists()
    assert not (THEME / "login-password.ftl").exists()


BAM_PAGES = (
    "login-otp",
    "login-config-totp",
    "webauthn-authenticate",
    "webauthn-error",
    "select-authenticator",
    "error",
    "info",
    "login-page-expired",
    "login-verify-email",
    "field",
    "buttons",
    "password-commons",
)


def test_719_t11_every_authentication_screen_uses_bam_markup_not_patternfly_chrome() -> None:
    for page in BAM_PAGES:
        text = (THEME / f"{page}.ftl").read_text(encoding="utf-8")
        assert "pf-v5" not in text, page
        assert "bl-" in text, page


def test_719_t12_the_screens_keep_keycloak_in_charge_of_credentials() -> None:
    """No ROPC, no iframe, no credential forwarding: forms post to Keycloak's own loginAction."""
    for path in THEME.glob("*.ftl"):
        text = path.read_text(encoding="utf-8")
        assert "<iframe" not in text, path.name
        assert "grant_type" not in text, path.name
    otp = (THEME / "login-otp.ftl").read_text(encoding="utf-8")
    assert 'action="${url.loginAction}"' in otp
    assert 'name="totp"' in (THEME / "field.ftl").read_text(encoding="utf-8") or "fieldName" in otp
