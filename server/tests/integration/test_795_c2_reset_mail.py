"""#795 phase C2, item 8, against the real stack: Keycloak and Mailpit (TD §19.3).

The sign-in page offers "Forgot password?" (resetPasswordAllowed, set by keycloak-seed next to the
Mailpit mail server), and asking for a reset sends the reset email. The invite email is
test_rbac_keycloak.test_e2_4_t01. Nothing changes a password: the link in the email is not followed.
"""

import html
import re
import time

import httpx
import pytest

from .test_keycloak_realm import Browser, authorize, pkce
from .test_rbac_keycloak import MAILPIT

pytestmark = pytest.mark.integration

USER = "fde-a2"  # a seed user; the email only offers a reset, it changes nothing
ADDRESS = f"{USER}@sbam.test"


def reset_mails() -> int:
    found = httpx.get(f"{MAILPIT}/search", params={"query": f"to:{ADDRESS}"}, timeout=10).json()
    return int(found["messages_count"])


def test_795_c_t20_forgot_password_on_the_sign_in_page_sends_the_reset_email() -> None:
    before = reset_mails()
    _, challenge = pkce()
    with Browser() as http:
        page = authorize(http, "sbam-fde", code_challenge=challenge, code_challenge_method="S256")
        assert page.status_code == 200, page.text[:300]
        link = re.search(r'href="([^"]*login-actions/reset-credentials[^"]*)"', page.text)
        assert link, "the sign-in page offers no 'Forgot password?' (resetPasswordAllowed off)"
        # keycloak.v2 renders this href path-relative ("/realms/..."); resolve it like a browser
        form_page = http.get(str(page.url.join(html.unescape(link[1]))))
        assert form_page.status_code == 200, form_page.text[:300]
        form = re.search(r'<form[^>]*action="([^"]+)"', form_page.text)
        assert form, "no reset form"
        sent = http.post(html.unescape(form[1]), data={"username": USER})
        assert sent.status_code in (200, 302), sent.text[:300]

    for _ in range(20):  # Keycloak sends the email right after the form; allow Mailpit a moment
        if reset_mails() > before:
            break
        time.sleep(0.5)
    assert reset_mails() > before
