"""#795 phase C2, item 8, against a stack that has a mail server (TD §19.3). Deployed realms only.

The sign-in page offers "Forgot password?" (resetPasswordAllowed) when Keycloak has a mail server,
and asking for a reset is accepted. Dev has no mail server (ADR 0048: no catcher, Keycloak mail off,
self-service reset off), so this test skips there. Delivery itself is not asserted: it goes through
the real relay, whose inbox the suite cannot read. The invite email is
test_rbac_keycloak.test_e2_4_t01. Nothing changes a password: the link in the email is not followed.
"""

import html
import re

import pytest

from .test_keycloak_realm import Browser, authorize, pkce
from .test_rbac_keycloak import mail_server_configured

pytestmark = pytest.mark.integration

USER = "fde-a2"  # a seed user; the form only offers a reset, it changes nothing


@pytest.mark.skipif(
    not mail_server_configured(), reason="deployed only: dev has no mail server (ADR 0048)"
)
def test_795_c_t20_forgot_password_on_the_sign_in_page_accepts_a_reset_request() -> None:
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
