"""E2.4 against the real stack: live sbam-api, Postgres and Keycloak (TD §19.3).

T01 invites through the running API and checks the account and the BAM invitation email queued in
`email_outbox` (dev has no mail catcher, ADR 0048); T08 deactivates a seeded
FDE and checks Keycloak revoked their sessions. The race test makes two admins demote themselves at
once against real Postgres. All clean up: the invited user is deleted, and the seeded users get
their seed roles and status back even when an assertion fails.
"""

import os
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from .conftest import ENV_FILE
from .test_identity import API, admin_secret, keycloak_admin, sql
from .test_keycloak_realm import KC, TENANT_A, claims, login

pytestmark = pytest.mark.integration


def mail_server_configured() -> bool:
    """True where Keycloak has a mail server (a deployed realm, `SBAM_SMTP_HOST` set for the stack).
    Dev has none: Keycloak mail is off and the relay holds, so nothing is ever delivered."""
    value = os.environ.get("SBAM_SMTP_HOST", "")
    try:
        lines = Path(ENV_FILE).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []  # clean worktrees collect integration tests without private stack settings
    for line in lines:
        if not value and line.startswith("SBAM_SMTP_HOST="):
            value = line.split("=", 1)[1].strip()
    return bool(value)


@pytest.fixture
def admin() -> str:
    admin_secret()  # the stack must have sbam-api-admin, or user changes answer 503
    token: str = login("sbam-admin", "admin-a")["access_token"]
    return token


def call(method: str, path: str, token: str, **kwargs: Any) -> httpx.Response:
    headers = {"authorization": f"Bearer {token}", **kwargs.pop("headers", {})}
    return httpx.request(method, f"{API}{path}", headers=headers, timeout=30, **kwargs)


@pytest.fixture
def email() -> Iterator[str]:
    value = f"e24-{uuid.uuid4().hex[:8]}@sbam.test"
    yield value
    for user in keycloak_admin("GET", f"/users?email={value}&exact=true").json():
        keycloak_admin("DELETE", f"/users/{user['id']}")
    sql("DELETE FROM sbam.users WHERE email = :e", e=value)
    sql("DELETE FROM sbam.email_outbox WHERE to_email = :e", e=value)
    sql("DELETE FROM sbam.invitations WHERE email = :e", e=value)


def test_e2_4_t01_invite_creates_the_account_and_queues_the_bam_email(
    admin: str, email: str
) -> None:
    res = call("POST", "/admin/users/invite", admin, json={"email": email, "roles": ["sbam-fde"]})
    if res.status_code == 503 and not mail_server_configured():
        # Until the BAM invitation replaces Keycloak's invite mail (E-SMTP.6, #1265) the invite
        # asks Keycloak to send, and dev Keycloak has no mail server: nothing to assert yet.
        pytest.skip("dev has no mail server; the invite is BAM's own email only after #1265")
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "INVITED"
    user_id = res.json()["id"]

    [kc_user] = keycloak_admin("GET", f"/users?email={email}&exact=true").json()
    assert kc_user["id"] == user_id and kc_user["enabled"]
    roles = keycloak_admin("GET", f"/users/{user_id}/role-mappings/realm").json()
    assert "sbam-fde" in {r["name"] for r in roles}
    orgs = keycloak_admin("GET", f"/organizations/members/{user_id}/organizations").json()
    assert [o["alias"] for o in orgs] == [TENANT_A]

    # The audit row, read back through the API (E2.8).
    trail = call("GET", "/admin/audit", admin, params={"entity_type": "user", "entity_id": user_id})
    assert trail.status_code == 200, trail.text
    assert [r["action"] for r in trail.json()["items"]] == ["USER_INVITED"]
    assert trail.json()["items"][0]["after"] == {"email": email, "roles": ["sbam-fde"]}
    # Keycloak's own invite mail is not asserted: only a deployed realm has a mail server, and its
    # delivery is the relay's, not readable here. The BAM invitation email is the outbox row.
    queued = sql("SELECT state, template FROM sbam.email_outbox WHERE to_email = :e", e=email)
    if not queued:  # last, so every assertion above, the audit row included, already ran
        pytest.xfail("invite_user does not queue the BAM invitation email yet (E-SMTP.6, #1265)")
    assert [row[1] for row in queued] == ["invitation"]
    if not mail_server_configured():
        assert queued[0][0] == "PENDING"  # dev: the relay holds, nothing is sent


def test_e2_4_t08_deactivate_revokes_sessions(admin: str) -> None:
    tokens = login("sbam-fde", "fde-a2")
    user_id = claims(tokens)["sub"]
    assert call("GET", "/me", tokens["access_token"]).status_code == 200  # mirrored
    users = call("GET", "/admin/users", admin).json()["items"]
    version = next(u["row_version"] for u in users if u["id"] == user_id)
    try:
        res = call(
            "PATCH",
            f"/admin/users/{user_id}",
            admin,
            headers={"if-match": f'"{version}"'},
            json={"active": False},
        )
        assert res.status_code == 200, res.text
        version = res.json()["row_version"]

        assert keycloak_admin("GET", f"/users/{user_id}").json()["enabled"] is False
        assert keycloak_admin("GET", f"/users/{user_id}/sessions").json() == []
        refresh = httpx.post(
            f"{KC}/protocol/openid-connect/token",
            data={
                "grant_type": "refresh_token",
                "client_id": "sbam-fde",
                "refresh_token": tokens["refresh_token"],
            },
            timeout=30,
        )
        assert refresh.status_code == 400 and refresh.json()["error"] == "invalid_grant"
        # The still-unexpired access token is refused too.
        assert call("GET", "/me", tokens["access_token"]).status_code == 401
    finally:
        res = call(
            "PATCH",
            f"/admin/users/{user_id}",
            admin,
            headers={"if-match": f'"{version}"'},
            json={"active": True},
        )
        assert res.status_code == 200, res.text
    assert call("GET", "/me", login("sbam-fde", "fde-a2")["access_token"]).status_code == 200


PORTAL = {"super-admin", "sbam-admin", "sbam-fde"}


def db_user(user_id: str) -> tuple[list[str], int]:
    [(roles, version)] = sql(
        "SELECT portal_roles, row_version FROM sbam.users WHERE id = :id", id=user_id
    )
    return sorted(roles), version


def kc_roles(user_id: str) -> list[str]:
    mappings = keycloak_admin("GET", f"/users/{user_id}/role-mappings/realm").json()
    return sorted(r["name"] for r in mappings if r["name"] in PORTAL)


def set_roles(token: str, user_id: str, roles: list[str]) -> httpx.Response:
    return call(
        "PATCH",
        f"/admin/users/{user_id}",
        token,
        headers={"if-match": f'"{db_user(user_id)[1]}"'},
        json={"roles": roles},
    )


def test_e2_4_concurrent_demotions_keep_one_admin(admin: str) -> None:
    """Two admins demote themselves at the same moment: the tenant row lock lets one through and
    the other gets LAST_ADMIN. Keycloak's role mapping follows the DB after every change."""
    admin_a = claims(login("sbam-admin", "admin-a"))["sub"]
    fde_a2 = claims(login("sbam-fde", "fde-a2"))["sub"]
    try:
        assert set_roles(admin, fde_a2, ["sbam-admin", "sbam-fde"]).status_code == 200
        assert kc_roles(fde_a2) == db_user(fde_a2)[0] == ["sbam-admin", "sbam-fde"]

        tokens = {admin_a: admin, fde_a2: login("sbam-admin", "fde-a2")["access_token"]}
        bodies = {admin_a: ["sbam-fde"], fde_a2: ["sbam-fde"]}
        for token in tokens.values():  # a new login bumps the row once; do it before the ETags
            assert call("GET", "/me", token).status_code == 200
        headers = {uid: {"if-match": f'"{db_user(uid)[1]}"'} for uid in tokens}
        barrier = threading.Barrier(2)
        results: dict[str, httpx.Response] = {}

        def demote(uid: str) -> None:
            barrier.wait()
            results[uid] = call(
                "PATCH",
                f"/admin/users/{uid}",
                tokens[uid],
                headers=headers[uid],
                json={"roles": bodies[uid]},
            )

        threads = [threading.Thread(target=demote, args=(uid,)) for uid in tokens]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        codes = sorted(r.status_code for r in results.values())
        assert codes == [200, 409], {u: r.text for u, r in results.items()}
        loser = next(r for r in results.values() if r.status_code == 409)
        assert loser.json()["code"] == "LAST_ADMIN"
        for uid in tokens:
            assert kc_roles(uid) == db_user(uid)[0]
    finally:
        # Back to the seed: admin-a is the admin, fde-a2 an FDE. Whoever is admin restores.
        if "sbam-admin" not in db_user(admin_a)[0]:
            rescuer = login("sbam-admin", "fde-a2")["access_token"]
            assert set_roles(rescuer, admin_a, ["sbam-admin"]).status_code == 200
        if db_user(fde_a2)[0] != ["sbam-fde"]:
            restorer = login("sbam-admin", "admin-a")["access_token"]
            assert set_roles(restorer, fde_a2, ["sbam-fde"]).status_code == 200
    assert kc_roles(admin_a) == db_user(admin_a)[0] == ["sbam-admin"]
    assert kc_roles(fde_a2) == db_user(fde_a2)[0] == ["sbam-fde"]
