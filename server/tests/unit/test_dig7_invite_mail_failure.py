"""DIG-7: when Keycloak cannot send the invitation email the answer says so, and nothing is kept."""

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import httpx
import pytest
from sbam_api.core.conventions import ApiError
from sbam_api.identity.keycloak_admin import KeycloakUsers
from sbam_contracts.api import ErrorCode

USER_ID = "11111111-2222-3333-4444-555555555555"
TENANT = uuid.UUID("6a1f3e2c-0b7d-4c55-9a51-1c2f0a7e4b11")


class FakeKeycloak(KeycloakUsers):
    def __init__(self, handler: Callable[[httpx.Request], httpx.Response]) -> None:
        super().__init__("http://kc/realms/bullm", "admin-client", "secret")
        self.requests: list[tuple[str, str]] = []
        self._handler = handler

    @contextmanager
    def _client(self) -> Iterator[httpx.Client]:
        def record(request: httpx.Request) -> httpx.Response:
            self.requests.append((request.method, request.url.path))
            return self._handler(request)

        with httpx.Client(transport=httpx.MockTransport(record)) as client:
            yield client


def _handler(mail_status: int) -> Callable[[httpx.Request], httpx.Response]:
    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path.endswith("/users"):
            return httpx.Response(201, headers={"location": f"http://kc/users/{USER_ID}"})
        if path.endswith("/role-mappings/realm") and request.method == "POST":
            return httpx.Response(204)
        if request.method == "GET" and "/roles/" in path:
            return httpx.Response(200, json={"id": "r", "name": path.rsplit("/", 1)[-1]})
        if request.method == "POST" and path.endswith("/members"):
            return httpx.Response(204)
        if path.endswith("/execute-actions-email"):
            return httpx.Response(mail_status)
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json=[])

    return handle


@pytest.mark.parametrize("mail_status", [400, 500])
def test_dig7_a_refused_email_is_reported_as_a_mail_problem_and_the_account_is_removed(
    mail_status: int,
) -> None:
    kc = FakeKeycloak(_handler(mail_status))
    with pytest.raises(ApiError) as caught:
        kc.invite(TENANT, "org-1", "new@acme.example", ["sbam-fde"])
    err = caught.value
    assert err.status == 503 and err.code is ErrorCode.IDP_UNAVAILABLE
    assert "invitation email could not be sent" in err.title
    assert err.detail and "SMTP" in err.detail and "Nothing was created" in err.detail
    assert ("DELETE", f"/admin/realms/bullm/users/{USER_ID}") in kc.requests  # rolled back


def test_dig7_a_working_mail_server_still_invites() -> None:
    kc = FakeKeycloak(_handler(204))
    assert kc.invite(TENANT, "org-1", "new@acme.example", ["sbam-fde"]) == USER_ID
    assert not [r for r in kc.requests if r[0] == "DELETE"]


def test_dig7_a_real_outage_is_still_an_outage() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(ApiError) as caught:
        FakeKeycloak(down).invite(TENANT, "org-1", "new@acme.example", ["sbam-fde"])
    assert caught.value.title.startswith("Identity provider unavailable")
