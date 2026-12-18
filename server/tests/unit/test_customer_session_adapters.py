"""Connected port orchestration with fake authority; not actual-role HTTP acceptance."""

from dataclasses import replace
from datetime import timedelta
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.identity.repositories.central import CentralCapture
from sbam_api.identity.repositories.session import GuardedSessionReader
from sbam_api.identity.request_adapters import (
    CustomerAdapterUnavailableError,
    CustomerSessionPorts,
    prepare_customer_session,
)
from sbam_api.identity.session_policy import SessionRole
from sbam_api.identity.session_transactions import Commit, Operation, Outcome
from sqlalchemy.orm import Session
from test_authentication_commit import CommitWorld
from test_customer_enrollment import World as EnrollmentWorld
from test_joined_customer_commands import NOW, World


def _ports(w: World) -> CustomerSessionPorts:
    user = CurrentUser(
        UUID(w.context.actor_id),
        w.binding.subject,
        UUID(w.context.tenant_id),
        frozenset({"sbam-fde"}),
        session_id=w.binding.keycloak_sid,
        client_id=w.binding.client_id,
        auth_time=int(NOW.timestamp()),
        acr="1",
        email="synthetic@example.test",
        email_verified=True,
    )
    return CustomerSessionPorts(
        w.session,
        user,
        w.context,
        w.binding,
        CentralCapture(uuid4(), uuid4(), uuid4(), 1, 1),
        1,
        w.authority,
        w.reader,
        w.permit,
        lambda: w.now,
    )


def test_ordinary_unknown_session_denies_without_enrollment_or_business(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = World(monkeypatch)
    try:
        w.reader.load.return_value = None
        result = _ports(w).admit(w.request, retain_until=NOW + timedelta(days=1), audit=w.audit)
        assert result.security.outcome == Outcome.DENY
        assert result.security.reason == "unknown_session" and not result.security.authorizes
        assert w.body_calls == 0 and w.stored() == []
    finally:
        w.close()


def test_joined_port_commits_business_and_security_in_same_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = World(monkeypatch)
    try:
        ports = _ports(w)
        result = ports.command(
            w.request,
            w.body,
            command_digest="b" * 64,
            retain_until=NOW + timedelta(days=1),
            audit=w.audit,
        )
        assert result.security.authorizes and result.value == "domain-result"
        assert [kind for kind, _ in w.stored()] == ["business", "audit", "journal"]
        with pytest.raises(CustomerAdapterUnavailableError, match="consumed"):
            ports.admit(w.request, retain_until=NOW + timedelta(days=1), audit=w.audit)
    finally:
        w.close()


def test_preliminary_admission_cannot_be_reused_as_business_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = World(monkeypatch)
    try:
        ports = _ports(w)
        assert ports.admit(
            w.request, retain_until=NOW + timedelta(days=1), audit=w.audit
        ).security.authorizes
        with pytest.raises(CustomerAdapterUnavailableError, match="consumed"):
            ports.command(
                w.request,
                w.body,
                command_digest="b" * 64,
                retain_until=NOW + timedelta(days=1),
                audit=w.audit,
            )
        assert w.body_calls == 0
    finally:
        w.close()


def test_ordinary_port_does_not_accept_revoke_as_access_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = World(monkeypatch)
    try:
        with pytest.raises(CustomerAdapterUnavailableError):
            _ports(w).admit(
                replace(w.request, operation=Operation.REVOKE_LEASE),
                retain_until=NOW + timedelta(days=1),
                audit=w.audit,
            )
        assert w.stored() == []
    finally:
        w.close()


def test_port_rejects_rebound_context_before_business(monkeypatch: pytest.MonkeyPatch) -> None:
    w = World(monkeypatch)
    try:
        with pytest.raises(CustomerAdapterUnavailableError):
            _ports(w).command(
                replace(w.request, binding=replace(w.binding, lease_id=str(uuid4()))),
                w.body,
                command_digest="b" * 64,
                retain_until=NOW + timedelta(days=1),
                audit=w.audit,
            )
        assert w.body_calls == 0
    finally:
        w.close()


def test_active_callback_port_composes_real_stager_with_commit_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = CommitWorld(monkeypatch)
    ports = CustomerSessionPorts(
        cast(Session, w.mock),
        w.proof.user,
        w.proof.context,
        w.proof.binding,
        w.capture,
        1,
        w.authority,
        Mock(spec=GuardedSessionReader),
        w.permit,
        lambda: w.now,
    )
    result = ports.first_login(w.proof, retain_until=w.now + timedelta(days=1))
    assert result.published and result.committed == Commit.YES
    assert w.rows["customer_session_leases"].id == UUID(w.proof.binding.lease_id)
    assert w.rows["audit_log"].action == "customer_session.enrolled"
    w.mock.commit.assert_called_once()
    w.mock.begin.assert_not_called()


def test_callback_proof_rebinding_never_stages_or_commits(monkeypatch: pytest.MonkeyPatch) -> None:
    w = CommitWorld(monkeypatch)
    ports = CustomerSessionPorts(
        cast(Session, w.mock),
        w.proof.user,
        w.proof.context,
        w.proof.binding,
        w.capture,
        1,
        w.authority,
        Mock(spec=GuardedSessionReader),
        w.permit,
        lambda: w.now,
    )
    with pytest.raises(CustomerAdapterUnavailableError):
        ports.first_login(
            replace(w.proof, binding=replace(w.proof.binding, lease_id=str(uuid4()))),
            retain_until=w.now + timedelta(days=1),
        )
    assert not w.writes
    w.mock.commit.assert_not_called()


@pytest.mark.parametrize(
    "fault",
    ["execution", "credential", "actor", "tenant", "subject", "sid", "client", "role", "assurance"],
)
def test_prepare_refuses_incompatible_transport_or_unheld_boundary_before_global_sql(
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    w = EnrollmentWorld()
    events: list[str] = []
    user = w.proof.user
    if fault == "actor":
        user = replace(user, user_id=uuid4())
    elif fault == "tenant":
        user = replace(user, tenant_id=uuid4())
    elif fault == "subject":
        user = replace(user, keycloak_sub="other")
    elif fault == "sid":
        user = replace(user, session_id="other")
    elif fault == "client":
        user = replace(user, client_id="other")
    elif fault == "role":
        user = replace(user, roles=frozenset())
    elif fault == "assurance":
        user = replace(user, email_verified=False)

    def execution(_: Session, __: Any) -> None:
        events.append("execution")
        if fault == "execution":
            raise RuntimeError("boundary unavailable")

    def credential(_: Session, __: Any) -> None:
        events.append("credential")
        if fault == "credential":
            raise RuntimeError("credential unavailable")

    monkeypatch.setattr(
        "sbam_api.identity.request_adapters.CentralIdentityGuard",
        lambda *a, **kw: pytest.fail("must not reach global SQL"),
    )
    with pytest.raises((RuntimeError, ValueError, ApiError)):
        prepare_customer_session(
            cast(Session, w.mock),
            user=user,
            context=w.proof.context,
            binding=w.proof.binding,
            capture=w.capture,
            tenant_binding_revision=1,
            required_role=SessionRole.FDE,
            permit=w.permit,
            assert_execution_boundary_held=execution,
            assert_credential_held=credential,
            clock=lambda: w.now,
        )
    assert not w.reads and not w.writes


def test_prepare_assembles_guards_in_order_without_new_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = EnrollmentWorld()
    order: list[str] = []

    def execution(_: Session, __: Any) -> None:
        order.append("execution")

    def credential(_: Session, __: Any) -> None:
        order.append("credential")

    def central(*args: Any, **kwargs: Any) -> Any:
        order.append("R0")
        kwargs["assert_credential_held"](args[0], args[1])
        return object()

    def customer(*args: Any, **kwargs: Any) -> Any:
        order.append("R2-R4")
        return w.authority

    reader = Mock(spec=GuardedSessionReader)

    def load_reader(*args: Any) -> Any:
        order.append("reader")
        return reader

    monkeypatch.setattr("sbam_api.identity.request_adapters.CentralIdentityGuard", central)
    monkeypatch.setattr("sbam_api.identity.request_adapters.CustomerAuthorityGuard", customer)
    monkeypatch.setattr("sbam_api.identity.request_adapters.GuardedSessionReader", load_reader)
    ports = prepare_customer_session(
        cast(Session, w.mock),
        user=w.proof.user,
        context=w.proof.context,
        binding=w.proof.binding,
        capture=w.capture,
        tenant_binding_revision=1,
        required_role=SessionRole.FDE,
        permit=w.permit,
        assert_execution_boundary_held=execution,
        assert_credential_held=credential,
        clock=lambda: w.now,
    )
    assert order == ["execution", "credential", "R0", "execution", "credential", "R2-R4", "reader"]
    assert ports.reader is reader and ports.authority is w.authority
    w.mock.begin.assert_not_called()
    w.mock.commit.assert_not_called()


@pytest.mark.parametrize(
    "role,roles,expected_minimum",
    [
        (SessionRole.FDE, frozenset({"sbam-fde"}), 1),
        (SessionRole.ADMIN, frozenset({"sbam-admin"}), 1),  # owner policy 2026-12-17: MFA optional
        (SessionRole.ANY, frozenset({"sbam-fde"}), 1),
        (SessionRole.ANY, frozenset({"sbam-admin"}), 1),
    ],
)
def test_ordinary_access_assurance_bar_is_acr_1_for_every_role(
    monkeypatch: pytest.MonkeyPatch,
    role: SessionRole,
    roles: frozenset[str],
    expected_minimum: int,
) -> None:
    """Ordinary authorised access needs acr 1 (a verified password sign-in) for Admin and FDE alike; a second
    factor is optional at sign-in (owner policy 2026-12-17). Privileged operations ask for a fresh acr 2
    themselves (step-up), so no role silently gets a stronger or weaker bar here."""
    w = EnrollmentWorld()
    captured: list[int] = []

    def assurance(user: Any, *, minimum: int, max_age: Any = None, now: Any = None) -> Any:
        captured.append(minimum)
        return user

    monkeypatch.setattr("sbam_api.identity.request_adapters.require_assurance", assurance)
    monkeypatch.setattr(
        "sbam_api.identity.request_adapters.CentralIdentityGuard", lambda *a, **kw: object()
    )
    monkeypatch.setattr(
        "sbam_api.identity.request_adapters.CustomerAuthorityGuard", lambda *a, **kw: w.authority
    )
    monkeypatch.setattr(
        "sbam_api.identity.request_adapters.GuardedSessionReader",
        lambda *a: Mock(spec=GuardedSessionReader),
    )
    prepare_customer_session(
        cast(Session, w.mock),
        user=replace(w.proof.user, roles=roles),
        context=w.proof.context,
        binding=w.proof.binding,
        capture=w.capture,
        tenant_binding_revision=1,
        required_role=role,
        permit=w.permit,
        assert_execution_boundary_held=lambda *_: None,
        assert_credential_held=lambda *_: None,
        clock=lambda: w.now,
    )
    assert captured == [expected_minimum]
