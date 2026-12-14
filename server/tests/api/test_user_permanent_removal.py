"""An admin removes a DEACTIVATED member for good (POST /admin/users/{id}/erase).

Deactivate first, typed confirmation, never yourself, tenant-scoped, and fail closed under DB
routing. Same SQLite + fake Keycloak harness as test_rbac.py; the Keycloak account delete is faked.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import SecretStr
from sbam_api.identity import keycloak_erasure
from test_auth import ADMIN_A, FDE_A1, problem
from test_projects import ADMIN
from test_rbac import Harness


class FakeAccounts:
    deleted: list[str] = []

    def __init__(self, *_: object) -> None: ...

    def delete_account(self, keycloak_sub: str) -> bool:
        FakeAccounts.deleted.append(keycloak_sub)
        return True


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Harness]:
    harness = Harness(tmp_path)
    FakeAccounts.deleted = []
    monkeypatch.setattr(keycloak_erasure, "KeycloakAccounts", FakeAccounts)
    settings = harness.client.app.state.settings  # type: ignore[attr-defined]
    object.__setattr__(settings, "keycloak_admin_client_secret", SecretStr("x"))
    yield harness


def erase(h: Harness, user_id: str | uuid.UUID, confirm: str, reason: str = "left the company"):
    return h.call(
        "POST",
        f"/admin/users/{user_id}/erase",
        h.admin_a(),
        json={"confirm": confirm, "reason": reason},
    )


def second_admin(h: Harness) -> None:
    other = uuid.uuid4()
    assert h.call("GET", "/me", h.realm.token(other, **ADMIN)).status_code == 200


def test_removal_t01_an_active_user_must_be_deactivated_first(h: Harness) -> None:
    uid = h.user(FDE_A1)["id"]
    body = problem(erase(h, uid, uid), 409, "INVALID_TRANSITION")
    assert "deactivate" in body["detail"]
    assert FakeAccounts.deleted == []


def test_removal_t02_the_typed_confirmation_must_match(h: Harness) -> None:
    assert h.patch(FDE_A1, {"active": False}).status_code == 200
    problem(erase(h, h.user(FDE_A1)["id"], "someone-else@sbam.test"), 422, "VALIDATION_ERROR")
    assert FakeAccounts.deleted == []
    assert h.user(FDE_A1)["status"] == "DEACTIVATED"


def test_removal_t03_a_deactivated_user_is_removed_for_good(h: Harness) -> None:
    uid = h.user(FDE_A1)["id"]
    assert h.patch(FDE_A1, {"active": False}).status_code == 200

    res = erase(h, uid, uid)

    assert res.status_code == 200, res.text
    assert res.json()["removed"] is True and res.json()["account_deleted"] is True
    assert FakeAccounts.deleted == [str(FDE_A1)]
    [row] = h.audit_rows("USER_ERASED")
    assert "left the company" in str(row.after)
    assert erase(h, uid, uid).status_code in (409, 422)  # already erased: nothing more happens
    assert FakeAccounts.deleted == [str(FDE_A1)]


def test_removal_t04_an_admin_cannot_remove_themselves(h: Harness) -> None:
    second_admin(h)
    problem(erase(h, h.user(ADMIN_A)["id"], "x"), 409, "CONFLICT")
    assert FakeAccounts.deleted == []


def test_removal_t05_unknown_user_is_404(h: Harness) -> None:
    problem(erase(h, uuid.uuid4(), "x"), 404, "NOT_FOUND")


def test_removal_t06_fails_closed_under_db_routing(h: Harness) -> None:
    assert h.patch(FDE_A1, {"active": False}).status_code == 200
    object.__setattr__(h.client.app.state.settings, "db_routing", "on")  # type: ignore[attr-defined]
    uid = h.user(FDE_A1)["id"]
    res = erase(h, uid, uid)
    assert res.status_code == 501
    assert FakeAccounts.deleted == []
