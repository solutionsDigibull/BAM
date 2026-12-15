"""Admin Users BUG-02 / TC-25 (#1136): reactivating someone who never signed in makes them
INVITED again.

They become ACTIVE at their first sign-in, as any invite does. A user who has signed in goes back
to ACTIVE. Same SQLite + fake Keycloak harness as test_rbac.py.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from test_auth import FDE_A1
from test_rbac import FDE, Harness


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def invite(h: Harness, email: str = "qa+invite1@sbam.test") -> uuid.UUID:
    res = h.call(
        "POST", "/admin/users/invite", h.admin_a(), json={"email": email, "roles": ["sbam-fde"]}
    )
    assert res.status_code == 201, res.text
    return uuid.UUID(res.json()["id"])


def test_1136_t01_a_reactivated_invite_is_invited_again(h: Harness) -> None:
    new_id = invite(h)
    assert h.user(new_id)["status"] == "INVITED"
    assert h.patch(new_id, {"active": False}).json()["status"] == "DEACTIVATED"

    res = h.patch(new_id, {"active": True}, version=2)

    assert res.status_code == 200, res.text
    assert res.json()["status"] == "INVITED" and res.json()["last_login_at"] is None
    [row] = h.audit_rows("USER_REACTIVATED")
    assert row.before == {"status": "DEACTIVATED"} and row.after == {"status": "INVITED"}


def test_1136_t02_a_user_who_has_signed_in_is_active_again(h: Harness) -> None:
    assert h.user(FDE_A1)["last_login_at"] is not None  # signed in when the harness started
    assert h.patch(FDE_A1, {"active": False}).status_code == 200

    res = h.patch(FDE_A1, {"active": True}, version=2)

    assert res.status_code == 200 and res.json()["status"] == "ACTIVE"
    [row] = h.audit_rows("USER_REACTIVATED")
    assert row.after == {"status": "ACTIVE"}


def test_1136_t03_the_reactivated_invite_becomes_active_at_first_sign_in(h: Harness) -> None:
    new_id = invite(h)
    h.patch(new_id, {"active": False})
    h.patch(new_id, {"active": True}, version=2)

    # an UNVERIFIED mailbox never activates (RED item B, legacy twin of mirror_login_v1): still
    # INVITED
    h.call(
        "GET",
        "/me",
        h.realm.token(new_id, email="qa+invite1@sbam.test", email_verified=False, **FDE),
    )
    assert h.user(new_id)["status"] == "INVITED"
    # the verified invited address activates it at first sign-in
    token = h.realm.token(new_id, email="qa+invite1@sbam.test", email_verified=True, **FDE)
    assert h.call("GET", "/me", token).status_code == 200

    assert h.user(new_id)["status"] == "ACTIVE"
