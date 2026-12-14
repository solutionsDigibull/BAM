"""DIG-7: every Keycloak admin failure is the same 503 to the caller, so the log must say which step
failed and the likely config cause (secret, URL, service-account roles), without leaking a secret.
"""

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
import pytest
from sbam_api.core.conventions import ApiError
from sbam_api.identity.keycloak_admin import KeycloakUsers, why_failed
from sbam_contracts.api import ErrorCode

TENANT = uuid.UUID("6a1f3e2c-0b7d-4c55-9a51-1c2f0a7e4b11")
SECRET = "s3cr3t-value-must-never-be-logged"  # noqa: S105 (a fake, to prove it is never logged)
REALM = "http://kc.internal/realms/bullm"


def _status_error(status: int, method: str, url: str) -> httpx.HTTPStatusError:
    request = httpx.Request(method, url)
    return httpx.HTTPStatusError(
        "x", request=request, response=httpx.Response(status, request=request)
    )


def _invite(kc: KeycloakUsers) -> ApiError:
    with pytest.raises(ApiError) as caught:
        kc.invite(TENANT, "org-1", "new@acme.example", ["sbam-fde"])
    return caught.value


def _log_text(caplog: pytest.LogCaptureFixture) -> str:
    return "\n".join(r.getMessage() for r in caplog.records)


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, "KEYCLOAK_ADMIN_CLIENT_SECRET"),
        (400, "KEYCLOAK_ADMIN_CLIENT_SECRET"),
        (404, "KEYCLOAK_INTERNAL_URL"),
    ],
)
def test_dig7_t01_a_refused_token_request_names_the_secret_or_the_url(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, status: int, expected: str
) -> None:
    token_url = f"{REALM}/protocol/openid-connect/token"

    def refuse(*_a: object, **_k: object) -> httpx.Response:
        return httpx.Response(status, request=httpx.Request("POST", token_url))

    monkeypatch.setattr(httpx, "post", refuse)
    caplog.set_level(logging.WARNING, logger="sbam_api.identity")
    err = _invite(KeycloakUsers(REALM, "sbam-api-admin", SECRET))
    assert (
        err.status == 503 and err.code is ErrorCode.IDP_UNAVAILABLE
    )  # the caller's answer is unchanged
    text = _log_text(caplog)
    assert expected in text and f"{status} POST /realms/bullm/protocol/openid-connect/token" in text
    assert SECRET not in text


def test_dig7_t02_a_forbidden_admin_call_names_the_missing_service_account_roles(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Kc(KeycloakUsers):
        @contextmanager
        def _client(self) -> Iterator[httpx.Client]:
            def deny(request: httpx.Request) -> httpx.Response:
                return httpx.Response(403)

            with httpx.Client(transport=httpx.MockTransport(deny)) as client:
                yield client

    caplog.set_level(logging.WARNING, logger="sbam_api.identity")
    err = _invite(Kc(REALM, "sbam-api-admin", SECRET))
    assert err.status == 503
    text = _log_text(caplog)
    assert "403 POST /admin/realms/bullm/users" in text and "manage-users" in text


def test_dig7_t03_an_unreachable_keycloak_names_the_internal_url(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def down(*_a: object, **_k: object) -> httpx.Response:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "post", down)
    caplog.set_level(logging.WARNING, logger="sbam_api.identity")
    assert _invite(KeycloakUsers(REALM, "sbam-api-admin", SECRET)).status == 503
    text = _log_text(caplog)
    assert "ConnectError" in text and "KEYCLOAK_INTERNAL_URL" in text


def test_dig7_t04_an_admin_url_without_realms_is_reported_when_it_is_configured(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR, logger="sbam_api.identity")
    KeycloakUsers("http://kc.internal", "sbam-api-admin", SECRET)
    assert "no /realms/ segment" in _log_text(caplog)
    caplog.clear()
    KeycloakUsers(REALM, "sbam-api-admin", SECRET)
    assert not caplog.records


@pytest.mark.parametrize(
    ("exc", "hint"),
    [
        (_status_error(404, "GET", "http://kc/users"), "wrong admin path"),
        (_status_error(500, "POST", "http://kc/admin/realms/bullm/users"), "refused the request"),
    ],
)
def test_dig7_t05_other_failures_are_classified(exc: httpx.HTTPStatusError, hint: str) -> None:
    assert hint in why_failed(exc)


def test_dig7_t06_the_failure_text_never_carries_the_query_or_the_body() -> None:
    exc = _status_error(
        403, "GET", "http://kc/admin/realms/bullm/users?email=a%40b.example&token=abc"
    )
    text = why_failed(exc)
    assert "email" not in text and "token=abc" not in text


def test_dig7_t07_a_working_keycloak_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/users"):
            return httpx.Response(201, headers={"location": "http://kc/users/u1"})
        if request.method == "GET" and "/roles/" in request.url.path:
            return httpx.Response(200, json={"id": "r", "name": "sbam-fde"})
        return httpx.Response(204)

    class Kc(KeycloakUsers):
        @contextmanager
        def _client(self) -> Iterator[httpx.Client]:
            with httpx.Client(transport=httpx.MockTransport(handler)) as client:
                yield client

    caplog.set_level(logging.DEBUG, logger="sbam_api.identity")
    assert Kc(REALM, "sbam-api-admin", SECRET).invite(TENANT, "org-1", "a@b.example", ["sbam-fde"])
    assert not caplog.records
