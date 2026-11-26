"""Admin Users SEC-BUG-01 / SEC-13 (#1167): the invite API refuses an internationalised address, as
the UI does, so the two agree. Same SQLite + fake Keycloak harness as test_rbac.py. Non-ASCII
characters are written with chr(), so this file is ASCII."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sbam_contracts.identity import UserInvite
from test_auth import problem
from test_rbac import Harness

A_UMLAUT, O_UMLAUT, E_ACUTE = chr(0xE4), chr(0xF6), chr(0xE9)
IDN_DOMAIN = f"sec-idn@ex{A_UMLAUT}mple.test"
IDN_LOCAL = f"j{O_UMLAUT}s{E_ACUTE}@example.test"


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def invite(h: Harness, email: str) -> Any:
    return h.call(
        "POST", "/admin/users/invite", h.admin_a(), json={"email": email, "roles": ["sbam-fde"]}
    )


def test_1167_t01_an_internationalised_domain_is_refused_and_creates_no_user(h: Harness) -> None:
    before = len(h.call("GET", "/admin/users", h.admin_a()).json()["items"])
    body = problem(invite(h, IDN_DOMAIN), 422, "VALIDATION_ERROR")
    assert [e["path"] for e in body["errors"]] == ["email"]
    assert len(h.call("GET", "/admin/users", h.admin_a()).json()["items"]) == before
    assert h.users.calls == []  # Keycloak was never asked


@pytest.mark.parametrize("email", [IDN_DOMAIN, IDN_LOCAL], ids=["domain", "local-part"])
def test_1167_t02_the_contract_refuses_any_non_ascii_address(email: str) -> None:
    with pytest.raises(ValidationError) as err:
        UserInvite(email=email, roles=["sbam-fde"])
    assert [e["loc"] for e in err.value.errors()] == [("email",)]


def test_1167_t04_an_ascii_address_is_still_accepted_and_lowercased(h: Harness) -> None:
    res = invite(h, " Sec-Ok@Example.test ")
    assert res.status_code == 201, res.text
    assert res.json()["email"] == "sec-ok@example.test"
