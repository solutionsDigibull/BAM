"""Admin Users BUG-01 / TC-21 (#1135): an admin can't deactivate their own account; another
admin can.

Same SQLite + fake Keycloak harness as test_rbac.py.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from test_auth import ADMIN_A, problem
from test_projects import ADMIN
from test_rbac import Harness


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def second_admin(h: Harness) -> tuple[uuid.UUID, str]:
    """Another active admin in tenant A, so the last-admin rule is not what refuses."""
    other = uuid.uuid4()
    token = h.realm.token(other, **ADMIN)
    assert h.call("GET", "/me", token).status_code == 200
    return other, token


def test_1135_t02_an_admin_cannot_deactivate_themselves(h: Harness) -> None:
    second_admin(h)

    body = problem(h.patch(ADMIN_A, {"active": False}), 409, "CONFLICT")

    assert body["title"] == "You can't deactivate your own account"
    assert h.user(ADMIN_A)["status"] == "ACTIVE"
    assert h.audit_rows("USER_DEACTIVATED") == [] and h.users.calls == []
    assert h.call("GET", "/me", h.admin_a()).status_code == 200  # still signed in


def test_1135_t03_another_admin_can_still_deactivate_them(h: Harness) -> None:
    _, token = second_admin(h)

    res = h.call(
        "PATCH",
        f"/admin/users/{ADMIN_A}",
        token,
        headers={"if-match": '"1"'},
        json={"active": False},
    )

    assert res.status_code == 200, res.text
    assert res.json()["status"] == "DEACTIVATED"
    [row] = h.audit_rows("USER_DEACTIVATED")
    assert row.after == {"status": "DEACTIVATED"}


def test_1135_the_sole_admin_still_hears_last_admin(h: Harness) -> None:
    problem(h.patch(ADMIN_A, {"active": False}), 409, "LAST_ADMIN")


def test_1135_an_admin_can_still_change_their_own_roles_when_another_admin_exists(
    h: Harness,
) -> None:
    second_admin(h)
    res = h.patch(ADMIN_A, {"roles": ["sbam-admin", "sbam-fde"]})
    assert res.status_code == 200, res.text
