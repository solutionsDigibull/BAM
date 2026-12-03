"""#1396 against an explicitly owned disposable pinned Keycloak, never the demo.

Requires PROFILE_TEST_CONTAINER (label sbam.test.issue=1396), PROFILE_TEST_URL,
PROFILE_TEST_ADMIN and PROFILE_TEST_PASSWORD. Creates/deletes only unique scratch realms.
"""

import base64
import hashlib
import html
import json
import os
import re
import secrets
import subprocess
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from sbam_api.identity.provisioning_provider import BINDING, MARKER, TENANT

pytestmark = pytest.mark.integration
REALM_FILE = Path(__file__).resolve().parents[3] / "compose/keycloak/realm-bullm.json"
PINNED_IMAGE = (
    "quay.io/keycloak/keycloak:26.8.0@sha256:"
    "b0f60d489d51c5d113390bdf5461d4c06e6051be026c05549f2e1e10ec352bcc"
)
CALLBACK = "http://127.0.0.1:43961/callback"
MARKERS = {MARKER, BINDING, TENANT}
VALUES = {
    MARKER: ["10000000-0000-4000-8000-000000000001"],
    BINDING: ["a" * 64],
    TENANT: ["20000000-0000-4000-8000-000000000002"],
}


def _json_command(*args: str) -> Any:
    # Internal calls use fixed Docker inspect commands, argv only, never a shell.
    return json.loads(
        subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL)  # noqa: S603
    )


def _owned_origin() -> str:
    container = os.environ.get("PROFILE_TEST_CONTAINER")
    if not container:
        pytest.skip("requires an owned disposable #1396 Keycloak runtime")
    origin = os.environ["PROFILE_TEST_URL"].rstrip("/")
    url = urlsplit(origin)
    assert url.scheme == "http" and url.hostname == "127.0.0.1"
    assert url.username is None and url.password is None
    assert not url.path and not url.query and not url.fragment and url.port
    runtime = _json_command("docker", "inspect", container)[0]
    assert runtime["State"]["Running"] is True
    assert runtime["Config"]["Labels"].get("sbam.test.issue") == "1396"
    assert runtime["Image"] == _json_command("docker", "image", "inspect", PINNED_IMAGE)[0]["Id"]
    bindings = runtime["NetworkSettings"]["Ports"]["8080/tcp"]
    assert bindings == [{"HostIp": "127.0.0.1", "HostPort": str(url.port)}]
    return origin


@dataclass
class World:
    http: httpx.Client = field(repr=False)
    name: str
    control: str
    default_profile: dict[str, Any]
    users: dict[bool, tuple[str, dict[str, str]]] = field(default_factory=dict, repr=False)

    @property
    def admin(self) -> str:
        return f"/admin/realms/{self.name}"

    def user(self, populated: bool) -> dict[str, Any]:
        response = self.http.get(f"{self.admin}/users/{self.users[populated][0]}")
        assert response.status_code == 200
        value: dict[str, Any] = response.json()
        return value


def _login(origin: str, realm: str, username: str, password: str) -> dict[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    parameters = {
        "client_id": "profile-proof",
        "response_type": "code",
        "scope": "openid",
        "redirect_uri": CALLBACK,
        "code_challenge": challenge.decode(),
        "code_challenge_method": "S256",
    }
    with httpx.Client(base_url=origin, timeout=15, follow_redirects=False) as browser:
        page = browser.get(f"/realms/{realm}/protocol/openid-connect/auth?{urlencode(parameters)}")
        cookies: dict[str, str] = {}
        for _ in range(5):
            assert page.status_code == 200
            form = re.search(r'<form[^>]*action="([^"]+)"', page.text)
            assert form is not None
            action = html.unescape(form[1])
            # A test must never follow an unexpected form outside its owned runtime.
            assert action.startswith(origin + "/")
            # Match existing Keycloak integration Browser behavior on loopback HTTP:
            # explicitly carry Secure fixture cookies only to this checked same origin.
            cookies.update(page.cookies.items())
            browser.cookies.clear()
            page = browser.post(
                action,
                data={"username": username, "password": password},
                headers={"Cookie": "; ".join(f"{key}={value}" for key, value in cookies.items())},
            )
            location = page.headers.get("location", "")
            if location.startswith(CALLBACK + "?"):
                code = parse_qs(urlsplit(location).query)["code"][0]
                break
        else:
            raise AssertionError("synthetic PKCE login did not reach its callback")
        response = browser.post(
            f"/realms/{realm}/protocol/openid-connect/token",
            data={
                "grant_type": "authorization_code",
                "client_id": "profile-proof",
                "code": code,
                "redirect_uri": CALLBACK,
                "code_verifier": verifier,
            },
        )
        assert response.status_code == 200
        return {
            "Authorization": "Bearer " + response.json()["access_token"],
            "Accept": "application/json",
        }


@pytest.fixture(scope="module")
def world() -> Iterator[World]:
    origin = _owned_origin()
    password = os.environ["PROFILE_TEST_PASSWORD"]
    with httpx.Client(base_url=origin, timeout=20, follow_redirects=False) as client:
        response = client.post(
            "/realms/master/protocol/openid-connect/token",
            data={
                "client_id": "admin-cli",
                "grant_type": "password",
                "username": os.environ["PROFILE_TEST_ADMIN"],
                "password": password,
            },
        )
        assert response.status_code == 200
        client.headers["Authorization"] = "Bearer " + response.json()["access_token"]
        suffix = uuid.uuid4().hex
        name, control = f"profile-1396-{suffix}", f"profile-1396-default-{suffix}"
        made: list[str] = []
        try:
            assert (
                client.post("/admin/realms", json={"realm": control, "enabled": True}).status_code
                == 201
            )
            made.append(control)
            response = client.get(f"/admin/realms/{control}/users/profile")
            assert response.status_code == 200
            default = response.json()
            body = json.loads(REALM_FILE.read_text().replace("${WEB_PORT:3000}", "3000"))
            body.update(realm=name, sslRequired="none")  # Only this loopback test realm.
            assert client.post("/admin/realms", json=body).status_code == 201
            made.append(name)
            result = World(client, name, control, default)
            assert (
                client.post(
                    f"{result.admin}/clients",
                    json={
                        "clientId": "profile-proof",
                        "publicClient": True,
                        "enabled": True,
                        "standardFlowEnabled": True,
                        "directAccessGrantsEnabled": False,
                        "redirectUris": [CALLBACK],
                        "attributes": {"pkce.code.challenge.method": "S256"},
                        # Only the synthetic proof client targets Account REST. Production
                        # portal clients and their existing token mappers remain unchanged.
                        "protocolMappers": [
                            {
                                "name": "account-proof-audience",
                                "protocol": "openid-connect",
                                "protocolMapper": "oidc-audience-mapper",
                                "config": {
                                    "included.client.audience": "account",
                                    "access.token.claim": "true",
                                    "id.token.claim": "false",
                                },
                            },
                            {
                                "name": "account-proof-role",
                                "protocol": "openid-connect",
                                "protocolMapper": "oidc-usermodel-client-role-mapper",
                                "config": {
                                    "usermodel.clientRoleMapping.clientId": "account",
                                    "claim.name": "resource_access.account.roles",
                                    "multivalued": "true",
                                    "jsonType.label": "String",
                                    "access.token.claim": "true",
                                    "id.token.claim": "false",
                                },
                            },
                        ],
                    },
                ).status_code
                == 201
            )
            account = client.get(f"{result.admin}/clients", params={"clientId": "account"}).json()
            assert len(account) == 1 and account[0]["clientId"] == "account"
            role_url = f"{result.admin}/clients/{account[0]['id']}/roles/manage-account"
            role_response = client.get(role_url)
            assert role_response.status_code == 200
            for populated in (False, True):
                username = "owned" if populated else "unowned"
                response = client.post(
                    f"{result.admin}/users",
                    json={
                        "username": username,
                        "email": f"{username}@example.test",
                        "emailVerified": True,
                        "enabled": True,
                        "firstName": "Synthetic",
                        "lastName": "Fixture",
                        "attributes": VALUES if populated else {},
                        "credentials": [
                            {"type": "password", "value": password, "temporary": False}
                        ],
                    },
                )
                assert response.status_code == 201
                found = client.get(
                    f"{result.admin}/users", params={"username": username, "exact": "true"}
                ).json()
                assert len(found) == 1 and found[0]["username"] == username
                subject = str(uuid.UUID(found[0]["id"]))
                assert (
                    client.post(
                        f"{result.admin}/users/{subject}/role-mappings/clients/{account[0]['id']}",
                        json=[role_response.json()],
                    ).status_code
                    == 204
                )
                result.users[populated] = (subject, _login(origin, name, username, password))
                ready = client.get(f"/realms/{name}/account/", headers=result.users[populated][1])
                assert ready.status_code == 200
                assert "application/json" in ready.headers.get("content-type", "")
            yield result
        finally:
            # Exact names generated here; no enumerate/delete sweep and no demo realm access.
            for realm in reversed(made):
                assert client.delete(f"/admin/realms/{realm}").status_code == 204


def test_profile_t01_import_preserves_live_pinned_defaults(world: World) -> None:
    response = world.http.get(f"{world.admin}/users/profile")
    assert response.status_code == 200
    profile = response.json()
    defaults = {a["name"]: a for a in world.default_profile["attributes"]}
    actual = {a["name"]: a for a in profile["attributes"]}
    assert set(actual) == set(defaults) | MARKERS
    assert {name: actual[name] for name in defaults} == defaults
    assert profile["groups"] == world.default_profile["groups"]
    assert profile.get("unmanagedAttributePolicy") is None


def test_profile_t02_admin_marker_values_persist(world: World) -> None:
    actual = world.user(True).get("attributes", {})
    assert {name: actual.get(name) for name in MARKERS} == VALUES


@pytest.mark.parametrize("name", sorted(MARKERS))
@pytest.mark.parametrize("malformed", [False, True])
def test_profile_t02_admin_cannot_store_invalid_or_multiple_values(
    world: World, name: str, malformed: bool
) -> None:
    before = world.user(True)
    response = world.http.put(
        f"{world.admin}/users/{world.users[True][0]}",
        json={"attributes": {**VALUES, name: ["invalid"] if malformed else VALUES[name] * 2}},
    )
    assert response.status_code == 400
    assert world.user(True).get("attributes", {}) == before.get("attributes", {})


def test_profile_t03_account_read_and_admin_write_are_protected(world: World) -> None:
    response = world.http.get(f"/realms/{world.name}/account/", headers=world.users[True][1])
    assert response.status_code == 200
    assert not MARKERS.intersection(response.json().get("attributes", {}))
    response = world.http.put(
        f"{world.admin}/users/{world.users[True][0]}",
        headers=world.users[True][1],
        json={"attributes": {MARKER: ["40000000-0000-4000-8000-000000000004"]}},
    )
    assert response.status_code == 403
    assert {key: world.user(True).get("attributes", {}).get(key) for key in MARKERS} == VALUES


@pytest.mark.parametrize("name", sorted(MARKERS))
@pytest.mark.parametrize("populated", [False, True])
@pytest.mark.parametrize("attack", ["replace", "clear", "multiple"])
def test_profile_t03_account_cannot_change_markers(
    world: World, name: str, populated: bool, attack: str
) -> None:
    before = world.user(populated)
    alternative = "b" * 64 if name == BINDING else "40000000-0000-4000-8000-000000000004"
    values = [] if attack == "clear" else [alternative]
    if attack == "multiple":
        values += VALUES[name]
    response = world.http.post(
        f"/realms/{world.name}/account/",
        headers=world.users[populated][1],
        json={
            "username": before["username"],
            "email": before["email"],
            "firstName": "Allowed",
            "lastName": "Fixture",
            "attributes": {name: values},
        },
    )
    assert response.status_code in (200, 204, 400)
    after = world.user(populated)
    assert {key: after.get("attributes", {}).get(key) for key in MARKERS} == {
        key: before.get("attributes", {}).get(key) for key in MARKERS
    }


def test_profile_t04_allowed_profile_update_and_unmanaged_refusal(world: World) -> None:
    before = world.user(False)
    response = world.http.post(
        f"/realms/{world.name}/account/",
        headers=world.users[False][1],
        json={
            "username": before["username"],
            "email": before["email"],
            "firstName": "Changed",
            "lastName": "Fixture",
            "attributes": {"unmanaged-1396": ["synthetic"]},
        },
    )
    assert response.status_code in (200, 204)
    after = world.user(False)
    assert after["firstName"] == "Changed"
    assert "unmanaged-1396" not in after.get("attributes", {})


def test_profile_t04_allowed_update_omitting_markers_preserves_them(world: World) -> None:
    before = world.user(True)
    response = world.http.post(
        f"/realms/{world.name}/account/",
        headers=world.users[True][1],
        json={
            "username": before["username"],
            "email": before["email"],
            "firstName": "Permitted",
            "lastName": "Fixture",
        },
    )
    assert response.status_code in (200, 204)
    after = world.user(True)
    assert after["firstName"] == "Permitted"
    assert {key: after.get("attributes", {}).get(key) for key in MARKERS} == VALUES
