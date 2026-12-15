"""ERASURE-R8 (ADR 0049): permanent removal is an operator tool, not an HTTP route.

The legacy `POST /admin/users/{id}/erase` imported the erasure tools from a request handler, which
ADR 0049 forbids. It is gone for every role. The real control is `tenant_cli erase-user`, which runs
only on the host with the platform's database authority.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import ClassVar

import pytest
from sbam_api.identity import keycloak_erasure
from test_auth import FDE_A1
from test_rbac import Harness


class RecordingAccounts:
    deleted: ClassVar[list[str]] = []

    def __init__(self, *_: object) -> None: ...

    def delete_account(self, keycloak_sub: str) -> bool:
        RecordingAccounts.deleted.append(keycloak_sub)
        return True


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Harness]:
    harness = Harness(tmp_path)
    RecordingAccounts.deleted = []
    monkeypatch.setattr(keycloak_erasure, "KeycloakAccounts", RecordingAccounts)
    yield harness


def _tokens(h: Harness) -> dict[str, str]:
    return {"tenant admin": h.admin_a(), "fde": h.fde_a1(), "other tenant admin": h.admin_b()}


@pytest.mark.parametrize("role", ["tenant admin", "fde", "other tenant admin"])
def test_erase_r8_t01_no_role_can_erase_over_http(h: Harness, role: str) -> None:
    uid = h.user(FDE_A1)["id"]
    assert h.patch(FDE_A1, {"active": False}).status_code == 200  # deactivated: erase's best case

    res = h.call(
        "POST",
        f"/admin/users/{uid}/erase",
        _tokens(h)[role],
        json={"confirm": uid, "reason": "left the company"},
    )

    assert res.status_code in (404, 405), (role, res.status_code, res.text)
    assert RecordingAccounts.deleted == []
    assert h.user(FDE_A1)["status"] == "DEACTIVATED"  # still there, nothing scrubbed


def test_erase_r8_t02_unauthenticated_is_refused(h: Harness) -> None:
    res = h.client.post(
        f"/api/v1/admin/users/{uuid.uuid4()}/erase", json={"confirm": "x", "reason": "x"}
    )
    assert res.status_code in (401, 404, 405)
    assert RecordingAccounts.deleted == []


def test_erase_r8_t03_the_route_is_not_in_the_api_surface(h: Harness) -> None:
    paths = h.client.app.openapi()["paths"]  # type: ignore[attr-defined]
    assert [p for p in paths if "erase" in p] == []
