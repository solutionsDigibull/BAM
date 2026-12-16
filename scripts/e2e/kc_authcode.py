#!/usr/bin/env python
"""Script the Keycloak Authorization Code login (what the BFF does) to obtain an access token that
carries auth_time. Owned disposable realm only; synthetic credentials passed as arguments."""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import http.cookiejar
import os
import re
import sys
import urllib.parse
import urllib.request


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kc", default="http://127.0.0.1:18080")
    ap.add_argument("--realm", default="bullm")
    ap.add_argument("--client", default="sbam-swagger")
    ap.add_argument("--redirect", default="http://localhost:18000/api/v1/docs/oauth2-redirect")
    ap.add_argument("--user", required=True)
    ap.add_argument("--password", required=True)
    args = ap.parse_args()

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
        }
    )
    page = opener.open(f"{base}/auth?{auth_q}").read().decode()
    m = re.search(r'action="([^"]+)"', page)
    if not m:
        sys.exit("login form action not found")
    action = html.unescape(m.group(1))

    form = urllib.parse.urlencode({"username": args.user, "password": args.password}).encode()
    location = ""
    for _ in range(2):  # DIG-8: identity-first sign-in asks for the password on a second page
        try:
            resp = opener.open(
                urllib.request.Request(
                    action, data=form, headers={"Content-Type": "application/x-www-form-urlencoded"}
                )
            )
            location = resp.headers.get("Location", "")
            body = resp.read().decode()
        except _Captured as cap:
            location = cap.location
            break
        m = re.search(r'action="([^"]+)"', body)
        if location or 'name="password"' not in body or not m:
            break
        action = html.unescape(m.group(1))
        form = urllib.parse.urlencode({"password": args.password}).encode()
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
