"""Synthetic broker trust boundaries; no credentials loaded, no network, no SQL."""

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from sbam_api.tenancy.credential_broker import (
    ComponentCredentialGrant,
    ComponentPrincipalIssuer,
    PrincipalEndpoint,
)
from sbam_api.tenancy.principal_sessions import (
    PrincipalBinding,
    PrincipalCapability,
    PrincipalPurpose,
    PrincipalUnavailableError,
)
from test_tenant_principal_sessions import BINDING, CAP, NOW, URL_A

COMPONENT = UUID(int=5)
ENDPOINT = PrincipalEndpoint(BINDING, URL_A._replace(password=None, port=5432))
GRANT = ComponentCredentialGrant(
    COMPONENT, 1, frozenset({BINDING}), NOW, NOW + timedelta(minutes=5)
)
ISSUED = replace(CAP, url=ENDPOINT.url.set(password=CAP.url.password))


def test_broker_t01_exact_server_grant_and_endpoint_can_deliver() -> None:
    issuer = ComponentPrincipalIssuer(
        component_id=COMPONENT,
        current_grant=lambda: GRANT,
        endpoint=lambda _: ENDPOINT,
        deliver=lambda _: ISSUED,
        clock=lambda: NOW,
    )
    assert issuer(BINDING) == ISSUED
    assert "synthetic" not in repr(ENDPOINT)


@pytest.mark.parametrize(
    "binding",
    [
        replace(BINDING, purpose=PrincipalPurpose.COMMAND),
        replace(BINDING, purpose=PrincipalPurpose.PRIVATE),
        replace(BINDING, tenant_id=UUID(int=2)),
        replace(BINDING, credential_generation=2),
        replace(BINDING, login="other"),
    ],
)
def test_broker_t02_caller_cannot_escalate_purpose_tenant_or_generation(
    binding: PrincipalBinding,
) -> None:
    calls = []

    def deliver(_: PrincipalEndpoint) -> PrincipalCapability:
        calls.append(1)
        return ISSUED

    issuer = ComponentPrincipalIssuer(
        component_id=COMPONENT,
        current_grant=lambda: GRANT,
        endpoint=lambda _: ENDPOINT,
        deliver=deliver,
        clock=lambda: NOW,
    )
    with pytest.raises(PrincipalUnavailableError):
        issuer(binding)
    assert calls == []


@pytest.mark.parametrize(
    "change",
    [
        {"url": ISSUED.url.set(host="wrong.invalid")},
        {"url": ISSUED.url.set(port=5433)},
        {"url": ISSUED.url.update_query_dict({"sslmode": "require"})},
        {"binding": replace(BINDING, purpose=PrincipalPurpose.COMMAND)},
        {"issued_at": NOW + timedelta(seconds=1)},
        {"expires_at": NOW},
        {"expires_at": NOW + timedelta(seconds=61)},
    ],
)
def test_broker_t03_untrusted_delivery_result_is_never_exposed(change: dict[str, Any]) -> None:
    issuer = ComponentPrincipalIssuer(
        component_id=COMPONENT,
        current_grant=lambda: GRANT,
        endpoint=lambda _: ENDPOINT,
        deliver=lambda _: replace(ISSUED, **change),
        clock=lambda: NOW,
    )
    with pytest.raises(PrincipalUnavailableError, match="credential unavailable"):
        issuer(BINDING)


def test_broker_t04_changed_grant_after_blocking_delivery_refuses_without_retry() -> None:
    grant = [GRANT]
    calls = []

    def deliver(_: PrincipalEndpoint) -> PrincipalCapability:
        calls.append(1)
        grant[0] = replace(GRANT, revision=2)
        return ISSUED

    issuer = ComponentPrincipalIssuer(
        component_id=COMPONENT,
        current_grant=lambda: grant[0],
        endpoint=lambda _: ENDPOINT,
        deliver=deliver,
        clock=lambda: NOW,
    )
    with pytest.raises(PrincipalUnavailableError):
        issuer(BINDING)
    assert calls == [1]


@pytest.mark.parametrize("changed", [ISSUED.expires_at, NOW - timedelta(seconds=1)])
def test_broker_t05_expiry_after_delivery_and_backward_clock_refuse(changed: datetime) -> None:
    clock = [NOW]

    def deliver(_: PrincipalEndpoint) -> PrincipalCapability:
        clock[0] = changed
        return ISSUED

    issuer = ComponentPrincipalIssuer(
        component_id=COMPONENT,
        current_grant=lambda: GRANT,
        endpoint=lambda _: ENDPOINT,
        deliver=deliver,
        clock=lambda: clock[0],
    )
    with pytest.raises(PrincipalUnavailableError):
        issuer(BINDING)


def test_broker_t06_provider_exception_is_sanitized_no_secret_in_display() -> None:
    def deliver(_: PrincipalEndpoint) -> PrincipalCapability:
        raise RuntimeError("synthetic-sensitive-endpoint")

    issuer = ComponentPrincipalIssuer(
        component_id=COMPONENT,
        current_grant=lambda: GRANT,
        endpoint=lambda _: ENDPOINT,
        deliver=deliver,
        clock=lambda: NOW,
    )
    with pytest.raises(PrincipalUnavailableError) as caught:
        issuer(BINDING)
    assert "synthetic-sensitive-endpoint" not in str(caught.value)
    assert caught.value.__context__ is None and caught.value.__cause__ is None


@pytest.mark.parametrize(
    "grant",
    [
        replace(GRANT, component_id=UUID(int=9)),
        replace(GRANT, bindings=frozenset({replace(BINDING, purpose=PrincipalPurpose.PRIVATE)})),
        replace(GRANT, issued_at=NOW + timedelta(seconds=1)),
        replace(GRANT, issued_at=NOW - timedelta(seconds=1), expires_at=NOW),
    ],
)
def test_broker_t07_wrong_component_or_expired_grant_never_calls_delivery(
    grant: ComponentCredentialGrant,
) -> None:
    calls = []

    def deliver(_: PrincipalEndpoint) -> PrincipalCapability:
        calls.append(1)
        return ISSUED

    issuer = ComponentPrincipalIssuer(
        component_id=COMPONENT,
        current_grant=lambda: grant,
        endpoint=lambda _: ENDPOINT,
        deliver=deliver,
        clock=lambda: NOW,
    )
    with pytest.raises(PrincipalUnavailableError):
        issuer(BINDING)
    assert calls == []


def test_broker_t08_route_change_during_delivery_is_uncertain_refusal_not_retry() -> None:
    route = [ENDPOINT]
    calls = []

    def deliver(_: PrincipalEndpoint) -> PrincipalCapability:
        calls.append(1)
        route[0] = replace(ENDPOINT, url=ENDPOINT.url.set(host="new.invalid"))
        return ISSUED

    issuer = ComponentPrincipalIssuer(
        component_id=COMPONENT,
        current_grant=lambda: GRANT,
        endpoint=lambda _: route[0],
        deliver=deliver,
        clock=lambda: NOW,
    )
    with pytest.raises(PrincipalUnavailableError):
        issuer(BINDING)
    assert calls == [1]


def test_broker_t09_delivered_capability_must_not_outlive_its_component_grant() -> None:
    grant = replace(GRANT, expires_at=NOW + timedelta(seconds=10))
    issuer = ComponentPrincipalIssuer(
        component_id=COMPONENT,
        current_grant=lambda: grant,
        endpoint=lambda _: ENDPOINT,
        deliver=lambda _: ISSUED,
        clock=lambda: NOW,
    )
    with pytest.raises(PrincipalUnavailableError):
        issuer(BINDING)
