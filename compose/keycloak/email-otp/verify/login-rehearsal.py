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
from assurance_api import app_for
from fastapi.testclient import TestClient

TENANT = UUID("af283fb1-a1bb-44ce-9ee9-aa47eb430a4e")


def realm():
    source = Path(__file__).resolve().parents[2] / "realm-bullm.json"
    original = json.loads(source.read_text())
    client_scopes = [
        scope
        for scope in original["clientScopes"]
        if scope["name"] in {"basic", "organization", "roles", "profile", "email"}
    ]
    config = {
        "realm": "otp-drill",
        "enabled": True,
        "sslRequired": "none",
        "smtpServer": {
            "host": "fixture-mail",
            "port": "1025",
            "from": "sandbox@example.test",
        },
        "browserFlow": "bullm-browser-otp",
        "organizationsEnabled": True,
        "clientScopes": client_scopes,
        "roles": {"realm": [{"name": "sbam-admin"}, {"name": "sbam-fde"}]},
        "clients": [
            {
                "clientId": "portal",
                "enabled": True,
                "publicClient": True,
                "standardFlowEnabled": True,
                "directAccessGrantsEnabled": False,
                "redirectUris": ["http://127.0.0.1:49999/callback"],
                "defaultClientScopes": [scope["name"] for scope in client_scopes],
                "protocolMappers": [
                    {
                        "name": "sbam-api audience",
                        "protocol": "openid-connect",
                        "protocolMapper": "oidc-audience-mapper",
                        "config": {
                            "included.custom.audience": "sbam-api",
                            "access.token.claim": "true",
                            "id.token.claim": "false",
                        },
                    },
                    {
                        "name": "assurance",
                        "protocol": "openid-connect",
                        "protocolMapper": "oidc-acr-mapper",
                        "config": {
                            "access.token.claim": "true",
                            "id.token.claim": "true",
                        },
                    },
                ],
                "attributes": {
                    "pkce.code.challenge.method": "S256",
                    "minimum.acr.value": "2",
                },
            }
        ],
        "users": [
            {
                "username": "fixture",
                "enabled": True,
                "email": "fixture@example.test",
                "emailVerified": True,
                "firstName": "Fixture",
                "lastName": "Account",
                "realmRoles": ["sbam-admin"],
                "credentials": [
                    {
                        "type": "password",
                        "value": "synthetic-test-only",
                        "temporary": False,
                    },
                    {
                        "type": "otp",
                        "secretData": json.dumps({"value": "synthetic-totp-key"}),
                        "credentialData": json.dumps(
                            {
                                "subType": "totp",
                                "digits": 6,
                                "period": 30,
                                "algorithm": "HmacSHA1",
                            }
                        ),
                    },
                ],
            }
        ],
    }
    config["clients"].append(
        {
            **config["clients"][0],
            "clientId": "fde-portal",
            "attributes": {
                "pkce.code.challenge.method": "S256",
                "minimum.acr.value": "1",
            },
        }
    )
    config["users"].append(
        {
            **config["users"][0],
            "username": "fde-fixture",
            "email": "fde@example.test",
            "credentials": config["users"][0]["credentials"][:1],
            "realmRoles": ["sbam-fde"],
        }
    )
    for user in config["users"]:
        user["id"] = str(uuid4())
    config["organizations"] = [
        {
            "name": "Fixture Tenant",
            "alias": str(TENANT),
            "enabled": True,
            "members": [
                {
                    "id": user["id"],
                    "username": user["username"],
                    "membershipType": "UNMANAGED",
                }
                for user in config["users"]
            ],
        }
    ]
    config.pop("browserFlow")
    for client, name in zip(config["clients"], ("sbam-admin", "sbam-fde"), strict=True):
        client["clientId"] = name
        client["attributes"].pop("minimum.acr.value")
    Path(sys.argv[2]).write_text(json.dumps(config))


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
    assert len(matches) == 1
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
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .decode()
        .rstrip("=")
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
                if browser.get(
                    "/realms/otp-drill/.well-known/openid-configuration"
                ).is_success:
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
                        raise RuntimeError(
                            f"{method} {path}: {result.status_code}: {result.text}"
                        )
                    return result.json() if result.content else None

            module = Path(__file__).resolve().parents[2] / "harden_realm.py"
            spec = util.spec_from_file_location("harden_realm", module)
            harden = util.module_from_spec(spec)
            spec.loader.exec_module(harden)
            apply(Admin(), harden)
            repeat = Admin()
            apply(repeat, harden)
            assert repeat.writes == 0
        denied = browser.post(
            f"{prefix}/token",
            data={
                "grant_type": "password",
                "client_id": client_id,
                "username": username,
                "password": "synthetic-test-only",
            },
        )
        assert (
            denied.status_code == 400
            and denied.json()["error"] == "unauthorized_client"
        )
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
        assert otp.status_code == 200 and "Six-digit sign-in code" in otp.text
        for _ in range(20):
            messages = (
                inbox.get("/api/v1/messages").raise_for_status().json()["messages"]
            )
            messages = [item for item in messages if item["To"][0]["Address"] == email]
            if messages:
                break
            time.sleep(0.25)
        assert len(messages) == 1 and messages[0]["To"][0]["Address"] == email
        message = (
            inbox.get(f"/api/v1/message/{messages[0]['ID']}").raise_for_status().json()
        )
        sent_code = re.search(r"(?<!\d)\d{6}(?!\d)", message["Text"]).group()
        wrong_code = "000000" if sent_code != "000000" else "000001"
        wrong = browser.post(
            action(otp), data={"operation": "verify", "code": wrong_code}
        )
        assert wrong.status_code == 200 and "sign-in code is incorrect" in wrong.text
        if exhaust_attempts:
            second = browser.post(
                action(wrong), data={"operation": "verify", "code": wrong_code}
            )
            assert (
                second.status_code == 200 and "sign-in code is incorrect" in second.text
            )
            third = browser.post(
                action(second),
                data={"operation": "verify", "code": wrong_code},
                follow_redirects=True,
            )
            assert third.status_code == 200 and 'name="password"' in third.text
            assert not parse_qs(third.url.query.decode()).get("code")

            wrong = browser.post(
                action(third),
                data={"username": username, "password": "synthetic-test-only"},
            )
            assert wrong.status_code == 200 and "Six-digit sign-in code" in wrong.text
            messages = (
                inbox.get("/api/v1/messages").raise_for_status().json()["messages"]
            )
            fresh = [
                item
                for item in messages
                if item["ID"] != message["ID"] and item["To"][0]["Address"] == email
            ]
            assert len(fresh) == 1
            delivered = (
                inbox.get(f"/api/v1/message/{fresh[0]['ID']}").raise_for_status().json()
            )
            fresh_code = re.search(r"(?<!\d)\d{6}(?!\d)", delivered["Text"]).group()
            if fresh_code != sent_code:
                wrong = browser.post(
                    action(wrong), data={"operation": "verify", "code": sent_code}
                )
                assert (
                    wrong.status_code == 200
                    and "sign-in code is incorrect" in wrong.text
                )
            sent_code = fresh_code
        accepted = browser.post(
            action(wrong), data={"operation": "verify", "code": sent_code}
        )
        if admin:
            totp = accepted
            assert totp.status_code == 200 and 'name="otp"' in totp.text
            counter = (int(time.time()) // 30).to_bytes(8, "big")
            raw = hmac.digest(b"synthetic-totp-key", counter, "sha1")
            offset = raw[-1] & 15
            pin = (
                int.from_bytes(raw[offset : offset + 4], "big") & 0x7FFFFFFF
            ) % 1_000_000
            accepted = browser.post(action(totp), data={"otp": f"{pin:06d}"})
        assert accepted.is_redirect
        callback = urlparse(accepted.headers["Location"])
        assert (
            callback.netloc == "127.0.0.1:49999" and callback.path == "/callback"
        ), callback.path
        values = parse_qs(callback.query)
        assert values["state"] == ["fixture-state"]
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
        for token_name in ("id_token", "access_token"):
            token = tokens[token_name]
            signing_key = jwt.PyJWKSet.from_dict(keys)[
                jwt.get_unverified_header(token)["kid"]
            ].key
            options = {"verify_aud": token_name == "id_token"}
            claims = jwt.decode(
                token,
                signing_key,
                algorithms=["RS256"],
                issuer=issuer,
                audience=client_id,
                options=options,
            )
            assert claims.get("acr") == ("2" if admin else "1")
            assert claims.get("tenant_id") == [
                str(TENANT)
            ], "Organization mapper did not emit the tenant alias"
        subject = claims["sub"]
        with psycopg.connect(
            host="127.0.0.1",
            port=int(os.environ["BAM_TEST_PORT"]),
            user="postgres",
            password="synthetic-test-only",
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
                    WHERE u.subject = %s AND t.id = %s AND u.active AND t.active AND u.role = 'sbam-admin'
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

                assert request(tokens["id_token"]).status_code == 401
                checked = request(tokens["access_token"])
                if admin:
                    assert checked.status_code == 200 and checked.json() == {
                        "subject": subject
                    }, checked.text
                    other_tenant = uuid4()
                    db.execute(
                        "INSERT INTO assurance_tenants VALUES (%s, true)",
                        (other_tenant,),
                    )
                    db.execute(
                        "UPDATE assurance_users SET tenant_id = %s WHERE subject = %s",
                        (other_tenant, UUID(subject)),
                    )
                    assert request(tokens["access_token"]).status_code == 403
                    db.execute(
                        "UPDATE assurance_users SET tenant_id = %s WHERE subject = %s",
                        (TENANT, UUID(subject)),
                    )
                    db.execute(
                        "UPDATE assurance_tenants SET active = false WHERE id = %s",
                        (TENANT,),
                    )
                    assert request(tokens["access_token"]).status_code == 403
                    db.execute(
                        "UPDATE assurance_tenants SET active = true WHERE id = %s",
                        (TENANT,),
                    )
                    assert request(tokens["access_token"]).status_code == 200
                    db.execute(
                        "UPDATE assurance_users SET active = false WHERE subject = %s",
                        (UUID(subject),),
                    )
                    assert request(tokens["access_token"]).status_code == 403
                    db.execute(
                        "UPDATE assurance_users SET active = true, role = 'sbam-fde' WHERE subject = %s",
                        (UUID(subject),),
                    )
                    assert request(tokens["access_token"]).status_code == 403
                else:
                    assert checked.status_code == 403
    if exhaust_attempts:
        print(
            "PASS: three failed attempts reset the session, and a fresh login succeeds"
        )
    print(
        f"PASS: {client_id} rejected password grants and wrong OTP, then issued signed ACR {2 if admin else 1}"
    )


if __name__ == "__main__":
    if sys.argv[1] == "realm":
        realm()
    else:
        verify(admin=True)
        verify(admin=False, exhaust_attempts=True)
