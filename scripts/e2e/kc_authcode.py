#!/usr/bin/env python
"""Script the Keycloak Authorization Code login (what the BFF does) to obtain an access token that
carries auth_time. Owned disposable realm only; synthetic credentials passed as arguments."""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import html
import http.cookiejar
import os
import re
import struct
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kc", default="http://127.0.0.1:18080")
    ap.add_argument("--realm", default="bullm")
    ap.add_argument("--client", default="sbam-swagger")
    ap.add_argument("--redirect", default="http://localhost:18000/api/v1/docs/oauth2-redirect")
    ap.add_argument("--user", required=True)
    ap.add_argument(
        "--password",
        default=None,
        help="falls back to $KC_AUTHCODE_PASSWORD if omitted, so the password never appears in argv/ps",
    )
    ap.add_argument(
        "--acr",
        default="2",
        help="requested level of authentication (ADR 0055): 2 = password + a real second factor, as the portals "
        "request it; without it Keycloak runs only the password level and the MFA-all realm is never exercised",
    )
    ap.add_argument(
        "--totp-dir",
        default=os.environ.get("RT_TOTP_DIR", "/tmp/bam-rt-totp"),  # noqa: S108 - disposable local stack
        help="where each user's enrolled TOTP secret is kept (the realm is MFA-all: first login enrols, "
        "later logins answer the code)",
    )
    args = ap.parse_args()
    args.password = args.password or os.environ.get("KC_AUTHCODE_PASSWORD")
    if not args.password:
        sys.exit("password required: --password or $KC_AUTHCODE_PASSWORD")

    base = f"{args.kc}/realms/{args.realm}/protocol/openid-connect"
    # Local disposable HTTP stack: Keycloak marks KC_AUTH_SESSION_HASH Secure;SameSite=None, which
    # http.cookiejar would refuse to resend over plain http, producing a "cookie not found" 400.
    # A browser over http://localhost accepts it; mirror that here.
    jar = http.cookiejar.CookieJar(_PermissiveCookiePolicy())
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar), _CaptureRedirect(args.redirect)
    )

    verifier = base64.urlsafe_b64encode(os.urandom(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).rstrip(b"=").decode()
    auth_q = urllib.parse.urlencode(
        {
            "client_id": args.client,
            "response_type": "code",
            "scope": "openid",
            "redirect_uri": args.redirect,
            "state": "x",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            **({"acr_values": args.acr} if args.acr else {}),  # --acr "" omits it (probe a client's default)
        }
    )
    page = opener.open(f"{base}/auth?{auth_q}").read().decode()
    m = re.search(r'action="([^"]+)"', page)
    if not m:
        sys.exit("login form action not found")
    action = html.unescape(m.group(1))

    location, page = _submit(opener, action, {"username": args.user, "password": args.password})
    # MFA-all realm: Keycloak may ask to ENROL a TOTP (first sign-in) or to ANSWER one. Drive both, like the
    # browser harness does (server/tests/integration/kc_totp.py), keeping the secret per user for later logins.
    for _ in range(5):  # DIG-8: identity-first adds a password page before any MFA page
        if location or not page:
            break
        action_m = re.search(r'action="([^"]+)"', page)
        if not action_m:
            sys.exit(f"unexpected login page (no form): {re.sub(r'<[^>]+>', ' ', page)[:200]!r}")
        action = html.unescape(action_m.group(1))
        store = Path(args.totp_dir) / args.user
        if 'name="totpSecret"' in page:  # CONFIGURE_TOTP
            secret = re.search(r'name="totpSecret" value="([^"]+)"', page)
            if not secret:
                sys.exit("TOTP setup page without a secret")
            store.parent.mkdir(parents=True, exist_ok=True)
            store.write_text(f"{secret.group(1)}\n{int(time.time() // 30)}")  # secret, last counter used
            store.chmod(0o600)
            data = {"totp": _totp(secret.group(1).encode()), "totpSecret": secret.group(1), "userLabel": "e2e", "saveTOTPBtn": ""}
        elif 'name="password"' in page:  # DIG-8 identity-first: the username page is answered, now the password page
            data = {"password": args.password}
        elif 'name="otp"' in page:  # an enrolled user: answer with the NEXT window (Keycloak refuses a reused code)
            if not store.exists():
                sys.exit(f"{args.user} is asked for a TOTP but no secret is stored in {store}")
            secret_text, _, last = store.read_text().partition("\n")
            used = int(last or 0)
            counter = max(int(time.time() // 30) + 1, used + 1)  # one window ahead, never a code already used
            time.sleep(max(0.0, (counter - 1) * 30 - time.time()) + 0.5)  # stay inside Keycloak's look-ahead of one
            data = {"otp": _totp(secret_text.encode(), counter * 30)}
            store.write_text(f"{secret_text}\n{counter}")
        else:
            sys.exit(f"unhandled login step: {re.sub(r'<[^>]+>', ' ', page)[:200]!r}")
        location, page = _submit(opener, action, data)
    code_m = re.search(r"[?&]code=([^&]+)", location)
    if not code_m:
        sys.exit(f"no code in redirect: {location[:200]}")
    code = urllib.parse.unquote(code_m.group(1))

    token_body = urllib.parse.urlencode(
        {
            "grant_type": "authorization_code",
            "client_id": args.client,
            "code": code,
            "redirect_uri": args.redirect,
            "code_verifier": verifier,
        }
    ).encode()
    try:
        tok = urllib.request.urlopen(
            urllib.request.Request(
                f"{base}/token",
                data=token_body,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
        ).read().decode()
    except urllib.error.HTTPError as exc:
        sys.exit(f"token endpoint {exc.code}: {exc.read().decode()[:300]}")
    import json

    sys.stdout.write(json.loads(tok)["access_token"])


def _totp(secret: bytes, at: float | None = None) -> str:
    """RFC 6238, SHA-1, 6 digits, 30 s (Keycloak's defaults)."""
    counter = int((at if at is not None else time.time()) // 30)
    digest = hmac.new(secret, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0xF
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{value % 1_000_000:06d}"


def _submit(opener: urllib.request.OpenerDirector, action: str, data: dict[str, str]) -> tuple[str, str]:
    """POST a login step. Returns (redirect to the client when signed in, else the next page's HTML)."""
    body = urllib.parse.urlencode(data).encode()
    try:
        resp = opener.open(
            urllib.request.Request(action, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
        )
    except _Captured as cap:
        return cap.location, ""
    return resp.headers.get("Location", ""), resp.read().decode()


class _PermissiveCookiePolicy(http.cookiejar.DefaultCookiePolicy):
    def return_ok_secure(self, cookie: object, request: object) -> bool:  # type: ignore[override]
        return True


class _Captured(Exception):
    def __init__(self, location: str) -> None:
        self.location = location


class _CaptureRedirect(urllib.request.HTTPRedirectHandler):
    """Follow intra-Keycloak redirects, but capture the final redirect to the client redirect_uri
    (which carries the authorization code) instead of following it."""

    def __init__(self, redirect_uri: str) -> None:
        self._target = redirect_uri

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        if newurl.startswith(self._target):
            raise _Captured(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


if __name__ == "__main__":
    main()
