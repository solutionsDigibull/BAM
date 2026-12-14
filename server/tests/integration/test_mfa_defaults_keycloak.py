"""Mandatory MFA defaults against a REAL Keycloak and a real Chromium with a virtual security key.

The realm is rendered in the default mode (`all`): every user signs in with a second factor, the
first sign-in enrols it (so nobody is locked out), and the super-admin gets a WebAuthn security key
only (phishing-resistant: no relayable code, no TOTP fallback). Skipped when Docker, the pinned
image, Node or Playwright's Chromium is missing; in the PostgreSQL/Keycloak acceptance run it must
not skip.
"""

from collections.abc import Iterator

import pytest

from .kc_totp import Browser
from .test_a18_keycloak_hardening import STRONG, Keycloak, available, rendered, start
from .test_a18c_webauthn import browser_ready, credentials, key_browser

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def kc(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Keycloak]:
    if not available() or not browser_ready():
        pytest.skip("needs Docker, the pinned Keycloak image, Node and Playwright's Chromium")
    yield from start(tmp_path_factory.mktemp("kc"), rendered("all"))


def test_mfa_t01_an_fde_with_no_factor_is_sent_to_enrol_totp_at_first_sign_in(kc: Keycloak) -> None:
    kc.user("new-fde", "sbam-fde")
    web = Browser(kc.base, kc.realm, "sbam-fde")
    assert web.login("new-fde", STRONG) == "setup"  # password alone never reaches the application
    assert web.enrol()  # enrolling TOTP completes the sign-in


def test_mfa_t02_an_fde_with_totp_is_asked_for_a_code_every_sign_in(kc: Keycloak) -> None:
    kc.user("totp-fde", "sbam-fde")
    first = Browser(kc.base, kc.realm, "sbam-fde")
    assert first.login("totp-fde", STRONG) == "setup"
    first.enrol()
    again = Browser(kc.base, kc.realm, "sbam-fde")
    assert again.login("totp-fde", STRONG) == "totp"  # not "code": a second factor is demanded


def test_mfa_t03_an_admin_is_covered_by_the_same_default(kc: Keycloak) -> None:
    kc.user("new-admin", "sbam-admin")
    web = Browser(kc.base, kc.realm, "sbam-admin")
    assert web.login("new-admin", STRONG) == "setup"


def test_mfa_t04_a_super_admin_registers_a_key_never_totp_and_then_signs_in_with_it(
    kc: Keycloak,
) -> None:
    uid = kc.user("root-one", "super-admin")
    done = key_browser(kc, "root-one")
    assert done["outcome"] == "code" and "register-page" in done["steps"], done
    types = credentials(kc, uid)
    assert "webauthn" in types and "otp" not in types  # a key was enrolled; TOTP was never offered
    keys = done["credentials"]
    second = key_browser(kc, "root-one", keys=keys)
    assert second["outcome"] == "code"
    assert "authenticate-page" in second["steps"] and "other-way" not in second["steps"]


def test_mfa_t05_a_super_admin_cannot_sign_in_with_someone_elses_key(kc: Keycloak) -> None:
    kc.user("root-two", "super-admin")
    mine = key_browser(kc, "root-two")["credentials"]
    kc.user("root-three", "super-admin")
    other = key_browser(kc, "root-three")["credentials"]
    assert mine != other
    refused = key_browser(kc, "root-two", use_key=True, keys=other)
    assert refused["outcome"] != "code"
