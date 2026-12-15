"""DIG-8: on the deployed (rendered, hardened) realm, an FDE who belongs to two organisations is
asked which one to work in, and the token carries only that tenant. One organisation: no question,
its tenant. None (like super-admin): no question, no tenant. Against a throwaway Keycloak (A-18).

Keycloak 26.8 asks only from its Organization Identity-First step (username page, the choice, then
the password page), so `browser-mfa` keeps that step ahead of the forms (render_realm.mfa_flows).
"""

import base64
import html
import json
import re
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from .test_a18_keycloak_hardening import STRONG, Keycloak, available, rendered, start

pytestmark = pytest.mark.integration

TENANT_A = "11111111-1111-4111-8111-111111111111"
TENANT_B = "22222222-2222-4222-8222-222222222222"
CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"  # RFC 7636's pair for CHALLENGE


@pytest.fixture(scope="module")
def kc(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Keycloak]:
    if not available():
        pytest.skip("Docker or the pinned Keycloak image is not available locally")
    # `admins`: an FDE has no second factor, so the sign-in ends at the code
    for keycloak in start(tmp_path_factory.mktemp("kc"), rendered("admins")):
        two = keycloak.user("fde-two", "sbam-fde")
        one = keycloak.user("fde-one", "sbam-fde")
        keycloak.user("fde-none", "sbam-fde")
        a, b = _organization(keycloak, TENANT_A), _organization(keycloak, TENANT_B)
        for org, member in ((a, two), (b, two), (a, one)):
            added = keycloak.admin("POST", f"/organizations/{org}/members", json=member)
            assert added.status_code == 201, added.text
        yield keycloak


def _organization(kc: Keycloak, alias: str) -> str:
    body = {
        "name": f"Tenant {alias[:4]}",
        "alias": alias,
        "enabled": True,
        "domains": [{"name": f"t{alias[:4]}.test"}],
    }
    made = kc.admin("POST", "/organizations", json=body)
    assert made.status_code == 201, made.text
    return str(made.headers["location"].rsplit("/", 1)[1])


class Signed:
    def __init__(self) -> None:
        self.pages: list[str] = (
            []
        )  # what Keycloak asked, in order: username, organization, password
        self.choices: list[str] = []  # the organisations it offered
        self.tenant: list[str] | None = None


def sign_in(kc: Keycloak, username: str, pick: str | None = None) -> Signed:
    """The FDE portal's sign-in (scope `organization`), page by page, choosing `pick` if asked."""
    client = next(c for c in kc.realm["clients"] if c["clientId"] == "sbam-fde")
    redirect = client["redirectUris"][0].replace("*", "callback")
    http = httpx.Client(timeout=30, follow_redirects=False)

    def cookies() -> dict[str, str]:  # Keycloak's cookies are Secure: carried by hand over http
        return {"Cookie": "; ".join(f"{c.name}={c.value or ''}" for c in http.cookies.jar)}

    page = http.get(
        f"{kc.base}/realms/bullm/protocol/openid-connect/auth",
        params={
            "client_id": "sbam-fde",
            "redirect_uri": redirect,
            "response_type": "code",
            "scope": "openid profile email organization",  # client/src/lib/oidc-scope.ts
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
        },
    )
    out = Signed()
    for _ in range(6):
        where = page.headers.get("location", "")
        if page.status_code == 302 and where.startswith(redirect):
            break
        if page.status_code == 302:
            page = http.get(where, headers=cookies())
            continue
        assert page.status_code == 200, page.text[-300:]
        form = re.search(r'action="([^"]+)"', page.text)
        assert form, "no form on the page"
        if 'name="kc.org"' in page.text:
            out.pages.append("organization")
            out.choices = re.findall(r'name="kc\.org"[^>]*value="([^"]+)"', page.text)
            out.choices += re.findall(r'value="([^"]+)"[^>]*name="kc\.org"', page.text)
            data = {"kc.org": pick or out.choices[0]}
        elif 'name="username"' in page.text:
            out.pages.append("username")
            data = {"username": username}
        elif 'name="password"' in page.text:
            out.pages.append("password")
            data = {"password": STRONG}
        else:
            pytest.fail("unexpected page: " + page.text[-300:])
        page = http.post(html.unescape(form.group(1)), data=data, headers=cookies())
    where = page.headers.get("location", "")
    code = re.search(r"[?&]code=([^&]+)", where)
    assert code, f"no code: {page.status_code} {page.text[-300:]}"
    token = httpx.post(
        f"{kc.base}/realms/bullm/protocol/openid-connect/token",
        data={
            "grant_type": "authorization_code",
            "client_id": "sbam-fde",
            "code": code.group(1),
            "redirect_uri": redirect,
            "code_verifier": VERIFIER,
        },
    ).json()
    out.tenant = claims(token["access_token"]).get("tenant_id")
    return out


def claims(token: str) -> dict[str, Any]:
    part = token.split(".")[1]
    data: dict[str, Any] = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    return data


@pytest.mark.parametrize("pick", [TENANT_A, TENANT_B])
def test_dig8_t01_a_two_organisation_fde_chooses_and_gets_only_that_tenant(
    kc: Keycloak, pick: str
) -> None:
    signed = sign_in(kc, "fde-two", pick)
    assert signed.pages == ["username", "organization", "password"]
    assert sorted(signed.choices) == [TENANT_A, TENANT_B]
    assert signed.tenant == [pick]  # exactly one tenant: the API's rule (ADR 0002)


def test_dig8_t02_a_one_organisation_fde_is_not_asked(kc: Keycloak) -> None:
    signed = sign_in(kc, "fde-one")
    assert signed.pages == ["username", "password"]
    assert signed.tenant == [TENANT_A]


def test_dig8_t03_no_organisation_means_no_tenant_and_no_question(kc: Keycloak) -> None:
    signed = sign_in(kc, "fde-none")
    assert signed.pages == ["username", "password"]
    assert signed.tenant is None
