"""Exercise email OTP in a disposable Keycloak browser flow."""

import base64
import hashlib
import hmac
import json
import os
import re
import ssl
import sys
import time
from html.parser import HTMLParser
from importlib import util
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4

import httpx
import jwt
import psycopg
from apply_assurance import apply
from assurance_api import app_for, check_refreshed_authentication, token_verifier
from fastapi.testclient import TestClient
from sbam_api.core.conventions import ApiError
from sbam_api.identity.assurance import require_assurance

if not __debug__:
    raise SystemExit("Login rehearsal requires Python assertions enabled")
TENANT = UUID("af283fb1-a1bb-44ce-9ee9-aa47eb430a4e")


def realm():
    fixture = Path(__file__).with_name("realm-fixture.json")
    Path(sys.argv[2]).write_text(fixture.read_text())


class Forms(HTMLParser):

    def __init__(self, response):
        super().__init__()
        self.actions = []
        self.feed(response.text)

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == "form" and fields.get("method", "").lower() == "post":
            self.actions.append(fields["action"])


def action(response):
    response.raise_for_status()
    matches = [url for url in Forms(response).actions if "/login-actions/" in url]
    if not len(matches) == 1:
        raise RuntimeError("Login rehearsal check failed")
    return matches[0]


def verify(*, admin, exhaust_attempts=False):
    client_id, username, email = (
        ("sbam-admin", "fixture", "fixture@example.test")
        if admin
        else ("sbam-fde", "fde-fixture", "fde@example.test")
    )
    port = int(os.environ["BAM_KC_PORT"])
    mail = int(os.environ["BAM_MAIL_PORT"])
    prefix = "/realms/otp-drill/protocol/openid-connect"
    redirect = "http://127.0.0.1:49999/callback"
    verifier = "synthetic-verifier-" + "a" * 40
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    with (
        httpx.Client(
            base_url=f"https://127.0.0.1:{port}",
            trust_env=False,
            verify=ssl.create_default_context(cafile=os.environ["BAM_KC_CERT"]),
        ) as browser,
        httpx.Client(base_url=f"http://127.0.0.1:{mail}", trust_env=False) as inbox,
    ):
        for _ in range(75):
            try:
                if browser.get("/realms/otp-drill/.well-known/openid-configuration").is_success:
                    break
            except httpx.TransportError:
                pass
            time.sleep(1)
        else:
            raise RuntimeError("Disposable Keycloak did not become ready")
        if admin:
            token = (
                browser.post(
                    "/realms/master/protocol/openid-connect/token",
                    data={
                        "grant_type": "password",
                        "client_id": "admin-cli",
                        "username": "fixture-operator",
                        "password": "synthetic-test-only",
                    },
                )
                .raise_for_status()
                .json()["access_token"]
            )

            class Admin:
                writes = 0

                def api(self, method, path, body=None):
                    self.writes += method != "GET"
                    result = browser.request(
                        method,
                        "/admin/realms/otp-drill" + path,
                        json=body,
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    if result.is_error:
                        raise RuntimeError(f"{method} {path}: {result.status_code}: {result.text}")
                    return result.json() if result.content else None

            module = Path(__file__).resolve().parents[2] / "harden_realm.py"
            spec = util.spec_from_file_location("harden_realm", module)
            harden = util.module_from_spec(spec)
            spec.loader.exec_module(harden)
            apply(Admin(), harden)
            repeat = Admin()
            apply(repeat, harden)
            if not repeat.writes == 0:
                raise RuntimeError("Login rehearsal check failed")
        denied = browser.post(
            f"{prefix}/token",
            data={
                "grant_type": "password",
                "client_id": client_id,
                "username": username,
                "password": "synthetic-test-only",
            },
        )
        if not (denied.status_code == 400 and denied.json()["error"] == "unauthorized_client"):
            raise RuntimeError("Login rehearsal check failed")
        login_params = {
            "client_id": client_id,
            "redirect_uri": redirect,
            "response_type": "code",
            "scope": "openid",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "fixture-state",
        }
        login = browser.get(f"{prefix}/auth", params=login_params)
        otp = browser.post(
            action(login),
            data={"username": username, "password": "synthetic-test-only"},
        )
        if not (otp.status_code == 200 and "Six-digit sign-in code" in otp.text):
            raise RuntimeError("Login rehearsal check failed")
        for _ in range(20):
            messages = inbox.get("/api/v1/messages").raise_for_status().json()["messages"]
            messages = [item for item in messages if item["To"][0]["Address"] == email]
            if messages:
                break
            time.sleep(0.25)
        if not (len(messages) == 1 and messages[0]["To"][0]["Address"] == email):
            raise RuntimeError("Login rehearsal check failed")
        message = inbox.get(f"/api/v1/message/{messages[0]['ID']}").raise_for_status().json()
        sent_code = re.search("(?<!\\d)\\d{6}(?!\\d)", message["Text"]).group()
        wrong_code = "000000" if sent_code != "000000" else "000001"
        wrong = browser.post(action(otp), data={"operation": "verify", "code": wrong_code})
        if not (wrong.status_code == 200 and "sign-in code is incorrect" in wrong.text):
            raise RuntimeError("Login rehearsal check failed")
        if exhaust_attempts:
            second = browser.post(action(wrong), data={"operation": "verify", "code": wrong_code})
            if not (second.status_code == 200 and "sign-in code is incorrect" in second.text):
                raise RuntimeError("Login rehearsal check failed")
            third = browser.post(
                action(second),
                data={"operation": "verify", "code": wrong_code},
                follow_redirects=True,
            )
            if not (third.status_code == 200 and 'name="password"' in third.text):
                raise RuntimeError("Login rehearsal check failed")
            if parse_qs(third.url.query.decode()).get("code"):
                raise RuntimeError("Login rehearsal check failed")
            wrong = browser.post(
                action(third),
                data={"username": username, "password": "synthetic-test-only"},
            )
            if not (wrong.status_code == 200 and "Six-digit sign-in code" in wrong.text):
                raise RuntimeError("Login rehearsal check failed")
            messages = inbox.get("/api/v1/messages").raise_for_status().json()["messages"]
            fresh = [
                item
                for item in messages
                if item["ID"] != message["ID"] and item["To"][0]["Address"] == email
            ]
            if not len(fresh) == 1:
                raise RuntimeError("Login rehearsal check failed")
            delivered = inbox.get(f"/api/v1/message/{fresh[0]['ID']}").raise_for_status().json()
            fresh_code = re.search("(?<!\\d)\\d{6}(?!\\d)", delivered["Text"]).group()
            if fresh_code != sent_code:
                wrong = browser.post(action(wrong), data={"operation": "verify", "code": sent_code})
                if not (wrong.status_code == 200 and "sign-in code is incorrect" in wrong.text):
                    raise RuntimeError("Login rehearsal check failed")
            sent_code = fresh_code
        accepted = browser.post(action(wrong), data={"operation": "verify", "code": sent_code})
        if admin:
            totp = accepted
            if not (totp.status_code == 200 and 'name="otp"' in totp.text):
                raise RuntimeError("Login rehearsal check failed")
            counter = (int(time.time()) // 30).to_bytes(8, "big")
            raw = hmac.digest(b"synthetic-totp-key", counter, "sha1")
            offset = raw[-1] & 15
            pin = (int.from_bytes(raw[offset : offset + 4], "big") & 2147483647) % 1000000
            accepted = browser.post(action(totp), data={"otp": f"{pin:06d}"})
        if not accepted.is_redirect:
            raise RuntimeError("Login rehearsal check failed")
        callback = urlparse(accepted.headers["Location"])
        if not (callback.netloc == "127.0.0.1:49999" and callback.path == "/callback"):
            raise RuntimeError("Login rehearsal check failed")
        values = parse_qs(callback.query)
        if not values["state"] == ["fixture-state"]:
            raise RuntimeError("Login rehearsal check failed")
        tokens = (
            browser.post(
                f"{prefix}/token",
                data={
                    "grant_type": "authorization_code",
                    "client_id": client_id,
                    "redirect_uri": redirect,
                    "code": values["code"][0],
                    "code_verifier": verifier,
                },
            )
            .raise_for_status()
            .json()
        )
        issuer = f"https://127.0.0.1:{port}/realms/otp-drill"
        keys = browser.get(f"{prefix}/certs").raise_for_status().json()
        for field_name in ("id_token", "access_token"):
            token = tokens[field_name]
            signing_key = jwt.PyJWKSet.from_dict(keys)[jwt.get_unverified_header(token)["kid"]].key
            options = {"verify_aud": field_name == "id_token"}
            claims = jwt.decode(
                token,
                signing_key,
                algorithms=["RS256"],
                issuer=issuer,
                audience=client_id,
                options=options,
            )
            if not claims.get("acr") == ("2" if admin else "1"):
                raise RuntimeError("Login rehearsal check failed")
            if not claims.get("tenant_id") == [str(TENANT)]:
                raise RuntimeError("Login rehearsal check failed")
        verified = token_verifier(issuer, keys).verify(tokens["access_token"])
        try:
            require_assurance(verified, minimum=2 if admin else 1, max_age=300)
        except ApiError:
            print(
                json.dumps(
                    {
                        "acr_matches": verified.acr == ("2" if admin else "1"),
                        "has_session": bool(verified.session_id),
                        "has_email": bool(verified.email),
                        "email_verified": verified.email_verified,
                        "has_auth_time": verified.auth_time is not None,
                    }
                ),
                file=sys.stderr,
            )
            raise
        if admin:
            time.sleep(1.05)
            refreshed = (
                browser.post(
                    f"{prefix}/token",
                    data={
                        "grant_type": "refresh_token",
                        "client_id": client_id,
                        "refresh_token": tokens["refresh_token"],
                    },
                )
                .raise_for_status()
                .json()
            )
            check_refreshed_authentication(
                issuer, keys, tokens["access_token"], refreshed["access_token"]
            )
        subject = claims["sub"]
        with psycopg.connect(
            host="127.0.0.1",
            port=int(os.environ["BAM_TEST_PORT"]),
            user="postgres",
            password="synthetic-test-only",  # noqa: S106 - disposable fixture only
            autocommit=True,
        ) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS assurance_tenants (
                id uuid PRIMARY KEY, active boolean NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS assurance_users (
                subject uuid PRIMARY KEY, tenant_id uuid NOT NULL REFERENCES assurance_tenants (id),
                active boolean NOT NULL, role text NOT NULL
            )""")
            db.execute(
                "INSERT INTO assurance_tenants VALUES (%s, true) ON CONFLICT DO NOTHING",
                (TENANT,),
            )
            db.execute(
                "INSERT INTO assurance_users VALUES (%s, %s, true, 'sbam-admin')",
                (UUID(subject), TENANT),
            )

            def live_admin(user_id, tenant_id):
                return (
                    db.execute(
                        """
                    SELECT 1 FROM assurance_users u JOIN assurance_tenants t ON u.tenant_id = t.id
                    WHERE u.subject = %s AND t.id = %s AND u.active AND t.active
                      AND u.role = 'sbam-admin'
                    """,
                        (user_id, tenant_id),
                    ).fetchone()
                    is not None
                )

            with TestClient(app_for(issuer, keys, live_admin)) as api:

                def request(token):
                    return api.get(
                        "/admin/verification",
                        headers={"Authorization": f"Bearer {token}"},
                    )

                if not request(tokens["id_token"]).status_code == 401:
                    raise RuntimeError("Login rehearsal check failed")
                checked = request(tokens["access_token"])
                if admin:
                    if not (checked.status_code == 200 and checked.json() == {"subject": subject}):
                        raise RuntimeError("Login rehearsal check failed")
                    other_tenant = uuid4()
                    db.execute(
                        "INSERT INTO assurance_tenants VALUES (%s, true)",
                        (other_tenant,),
                    )
                    db.execute(
                        "UPDATE assurance_users SET tenant_id = %s WHERE subject = %s",
                        (other_tenant, UUID(subject)),
                    )
                    if not request(tokens["access_token"]).status_code == 403:
                        raise RuntimeError("Login rehearsal check failed")
                    db.execute(
                        "UPDATE assurance_users SET tenant_id = %s WHERE subject = %s",
                        (TENANT, UUID(subject)),
                    )
                    db.execute(
                        "UPDATE assurance_tenants SET active = false WHERE id = %s",
                        (TENANT,),
                    )
                    if not request(tokens["access_token"]).status_code == 403:
                        raise RuntimeError("Login rehearsal check failed")
                    db.execute(
                        "UPDATE assurance_tenants SET active = true WHERE id = %s",
                        (TENANT,),
                    )
                    if not request(tokens["access_token"]).status_code == 200:
                        raise RuntimeError("Login rehearsal check failed")
                    db.execute(
                        "UPDATE assurance_users SET active = false WHERE subject = %s",
                        (UUID(subject),),
                    )
                    if not request(tokens["access_token"]).status_code == 403:
                        raise RuntimeError("Login rehearsal check failed")
                    db.execute(
                        "UPDATE assurance_users SET active = true, role = 'sbam-fde' "
                        "WHERE subject = %s",
                        (UUID(subject),),
                    )
                    if not request(tokens["access_token"]).status_code == 403:
                        raise RuntimeError("Login rehearsal check failed")
                elif checked.status_code != 403:
                    raise RuntimeError("Login rehearsal check failed")
    if exhaust_attempts:
        print("PASS: three failed attempts reset the session, and a fresh login succeeds")
    print(
        f"PASS: {client_id} rejected password grants and wrong OTP, "
        f"then issued signed ACR {2 if admin else 1}"
    )


if __name__ == "__main__":
    if sys.argv[1] == "realm":
        realm()
    else:
        verify(admin=True)
        verify(admin=False, exhaust_attempts=True)
