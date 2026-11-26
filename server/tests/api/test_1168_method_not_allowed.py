"""SEC-BUG-02 / SEC-14 (#1168): a 405 answers with its own code, METHOD_NOT_ALLOWED, not
VALIDATION_ERROR. Same SQLite + fake Keycloak harness as test_rbac.py."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sbam_contracts.api import ErrorCode
from test_auth import FDE_A1, problem
from test_rbac import Harness


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def test_1168_t01_post_to_the_users_list_is_405_method_not_allowed(h: Harness) -> None:
    res = h.call("POST", "/admin/users", h.admin_a(), json={})
    body = problem(res, 405, "METHOD_NOT_ALLOWED")
    assert body["title"] == "Method not allowed"
    assert "GET" in res.headers["allow"]


def test_1168_t02_delete_on_a_user_is_405_method_not_allowed(h: Harness) -> None:
    res = h.call("DELETE", f"/admin/users/{FDE_A1}", h.admin_a())
    problem(res, 405, "METHOD_NOT_ALLOWED")
    assert h.user(FDE_A1)["status"] == "ACTIVE"  # nothing happened


def test_1168_t03_the_code_is_in_the_contract() -> None:
    assert ErrorCode.METHOD_NOT_ALLOWED.value == "METHOD_NOT_ALLOWED"
