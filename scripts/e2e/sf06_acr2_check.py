#!/usr/bin/env python
"""SF-06 ACR-2 step-up acceptance check (real stack). No password or token ever touches argv,
stdout beyond the verdict lines below, or a log file: the seed password comes in only via
$KC_AUTHCODE_PASSWORD (read by kc_authcode.py, not by this script), and the bearer token this
script obtains is held in a local variable and sent only as an HTTP header via urllib.

ADR 0060's acceptance target: an ADMIN write gated by `require_assurance(minimum=2)` succeeds once
a real second factor (TOTP) has actually completed (acr=2), and is refused when it hasn't.
`POST /admin/account-approvals` is used as the concrete gated route (approval_router.py: assurance
checked "before any work").
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

# localhost, not 127.0.0.1: the login form action is issued on localhost, and the AUTH_SESSION cookie
# is scoped to the host the form was fetched from, so a 127.0.0.1 fetch fails with "Restart login cookie not found".
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
KC = os.environ.get("SF06_KC_URL", "http://localhost:8080")
API = os.environ.get("SF06_API_URL", "http://localhost:8917")
REDIRECT = f"{API}/api/v1/docs/oauth2-redirect"
BODY = json.dumps({"purpose": "CREATE", "target_email": "sf06-acr2-check@example.com"}).encode()


def get_token(acr: str) -> str:
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kc_authcode.py")
    out = subprocess.run(
        [
            sys.executable, script,
            "--kc", KC, "--realm", "bullm", "--client", "sbam-swagger",
            "--redirect", REDIRECT, "--user", "admin-a", "--acr", acr,
            "--totp-dir", os.path.join(REPO_ROOT, ".workspace", "state", "sf06-totp"),  # TOTP secrets: .workspace/state (0700), never /tmp
        ],
        capture_output=True,
        text=True,
        env=os.environ,  # KC_AUTHCODE_PASSWORD, already in the parent's env, is never passed as argv
    )
    if out.returncode != 0:
        raise RuntimeError(f"token acquisition failed: {out.stderr.strip()[:300]}")
    return out.stdout.strip()


def acr_claim(token: str) -> object:
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload)).get("acr")


def admin_write_status(token: str) -> int:
    req = urllib.request.Request(
        f"{API}/api/v1/admin/account-approvals",
        data=BODY,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        return urllib.request.urlopen(req).status
    except urllib.error.HTTPError as exc:
        return exc.code


def main() -> int:
    if not os.environ.get("KC_AUTHCODE_PASSWORD"):
        sys.exit("set $KC_AUTHCODE_PASSWORD first (never as a CLI argument)")
    ok = True

    tok = get_token("2")
    acr, status = acr_claim(tok), admin_write_status(tok)
    print(f"positive (real TOTP, acr requested=2): acr claim={acr!r}, admin-write POST -> {status}")
    if acr == "2" and status in (200, 201):
        print("positive: PASS")
    else:
        print("positive: FAIL (expected acr='2' and 200/201)")
        ok = False

    tok = get_token("")
    acr, status = acr_claim(tok), admin_write_status(tok)
    print(f"negative (no step-up requested): acr claim={acr!r}, admin-write POST -> {status}")
    if status == 401:
        print("negative: PASS (refused, 401)")
    else:
        print(f"negative: FAIL (expected 401, got {status})")
        ok = False

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
