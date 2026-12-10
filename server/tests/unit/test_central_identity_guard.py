"""Synthetic adopted-Session proof; no actual PG lock or all-writer acceptance."""

from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sbam_api.identity.central_models import (
    GlobalPrincipal,
    GlobalSessionFamily,
    IdentityIssuer,
    PrincipalIdentity,
)
from sbam_api.identity.repositories.central import (
    CentralCapture,
    CentralIdentityGuard,
    CentralIdentityUnavailableError,
)
from sbam_api.identity.session_policy import Binding
from sbam_api.identity.session_transactions import CustomerContext, RecoveryPermit
from sqlalchemy.dialects.postgresql.base import PGDialect
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Session

postgres_dialect = cast(Callable[[], Dialect], PGDialect)

NOW = datetime(2026, 12, 4, tzinfo=UTC)


class World:
    def __init__(self) -> None:
        self.context = CustomerContext(str(uuid4()), str(uuid4()))
        self.binding = Binding(
            "https://idp.example", "subject", "sid", "lease", "web", self.context.tenant_id, 1
        )
        self.capture = CentralCapture(uuid4(), uuid4(), uuid4(), 1, 1)
        self.permit = RecoveryPermit(self.context, "deployment", 1, NOW + timedelta(seconds=30))
        self.now = NOW
        self.mock = Mock(spec=Session)
        self.mock.get_transaction.return_value = object()
        self.mock.in_transaction.return_value = True
        self.mock.in_nested_transaction.return_value = False
        self.mock.is_active = True
        self.mock.get_bind.return_value = SimpleNamespace(
            dialect=SimpleNamespace(name="postgresql")
        )
        self.mock.new, self.mock.dirty, self.mock.deleted = (), (), ()
        self.mock.no_autoflush = nullcontext()
        self.credential = Mock()
        self.rows: list[Any] = [
            IdentityIssuer(lifecycle="ACTIVE", issuer_uri=self.binding.issuer),
            GlobalPrincipal(account_state="ACTIVE", principal_security_epoch=1),
            PrincipalIdentity(
                binding_state="ACTIVE",
                principal_id=self.capture.principal_id,
                verified_at=NOW,
                evidence_ref="verified",
            ),
            GlobalSessionFamily(
                state="ACTIVE",
                family_generation=1,
                subject=self.binding.subject,
                keycloak_sid=self.binding.keycloak_sid,
            ),
        ]
        self.statements: list[Any] = []

        def scalar(statement: Any) -> Any:
            self.statements.append(statement)
            return self.rows[len(self.statements) - 1]

        self.mock.scalar.side_effect = scalar

    def guard(self) -> CentralIdentityGuard:
        return CentralIdentityGuard(
            cast(Session, self.mock),
            self.context,
            self.binding,
            self.capture,
            self.permit,
            assert_credential_held=self.credential,
            clock=lambda: self.now,
        )


def test_adopts_root_without_commit_and_locks_refreshed_rows_in_order() -> None:
    w = World()
    guard = w.guard()
    guard.assert_held()
    sql = [str(s.compile(dialect=postgres_dialect())) for s in w.statements]
    for statement, table in zip(
        sql,
        (
            "identity_issuers",
            "global_principals",
            "principal_identities",
            "global_session_families",
        ),
        strict=True,
    ):
        assert "FROM sbam." + table in statement
        assert "FOR SHARE" in statement
    assert all(s.get_execution_options()["populate_existing"] for s in w.statements)
    w.mock.begin.assert_not_called()
    w.mock.commit.assert_not_called()
    w.mock.rollback.assert_not_called()
    w.credential.assert_called_with(w.mock, w.context)


@pytest.mark.parametrize(
    "index,field,value",
    [
        (0, "lifecycle", "RETIRED"),
        (0, "issuer_uri", "https://other.example"),
        (1, "account_state", "DISABLED"),
        (1, "principal_security_epoch", 2),
        (2, "binding_state", "RETIRED"),
        (2, "principal_id", uuid4()),
        (2, "verified_at", None),
        (2, "evidence_ref", None),
        (3, "state", "REVOKED"),
        (3, "family_generation", 2),
        (3, "subject", "foreign"),
        (3, "keycloak_sid", "foreign"),
    ],
)
def test_rejects_current_state_or_binding_changes(index: int, field: str, value: Any) -> None:
    w = World()
    setattr(w.rows[index], field, value)
    with pytest.raises(CentralIdentityUnavailableError, match="central identity unavailable"):
        w.guard()


@pytest.mark.parametrize("index", range(4))
def test_missing_row_never_enrolls(index: int) -> None:
    w = World()
    w.rows[index] = None
    with pytest.raises(CentralIdentityUnavailableError):
        w.guard()
    assert len(w.statements) == index + 1
    w.mock.add.assert_not_called()


@pytest.mark.parametrize("index", range(4))
@pytest.mark.parametrize("elapsed", [30, -1])
def test_postwait_expiry_and_clock_regression_fail(index: int, elapsed: int) -> None:
    w = World()
    original = w.mock.scalar.side_effect

    def delayed(statement: Any) -> Any:
        row = original(statement)
        if len(w.statements) == index + 1:
            w.now = NOW + timedelta(seconds=elapsed)
        return row

    w.mock.scalar.side_effect = delayed
    with pytest.raises(CentralIdentityUnavailableError, match="recovery fence"):
        w.guard()
    assert len(w.statements) == index + 1


@pytest.mark.parametrize("fault", ["root", "closed", "nested", "dirty", "bind", "expired"])
def test_handle_refuses_invalidated_transaction_or_expired_permit(fault: str) -> None:
    w = World()
    guard = w.guard()
    if fault == "root":
        w.mock.get_transaction.return_value = object()
    elif fault == "closed":
        guard.close()
    elif fault == "nested":
        w.mock.in_nested_transaction.return_value = True
    elif fault == "dirty":
        w.mock.dirty = [object()]
    elif fault == "bind":
        w.mock.get_bind.return_value = object()
    else:
        w.now = w.permit.valid_until
    with pytest.raises(CentralIdentityUnavailableError):
        guard.assert_held()


def test_credential_failure_prevents_any_central_query() -> None:
    w = World()
    w.credential.side_effect = ValueError("credential unavailable")
    with pytest.raises(ValueError, match="credential unavailable"):
        w.guard()
    w.mock.scalar.assert_not_called()


def test_recovery_context_and_excessive_lifetime_refused_before_query() -> None:
    w = World()
    w.permit = replace(w.permit, context=CustomerContext(str(uuid4()), str(uuid4())))
    with pytest.raises(CentralIdentityUnavailableError):
        w.guard()
    w.mock.scalar.assert_not_called()
    w.permit = RecoveryPermit(w.context, "deployment", 1, NOW + timedelta(seconds=61))
    with pytest.raises(CentralIdentityUnavailableError):
        w.guard()
    w.mock.scalar.assert_not_called()


@pytest.mark.parametrize("fault", ["session", "context", "binding", "capture"])
def test_central_guard_cannot_be_borrowed_by_another_command_context(fault: str) -> None:
    w = World()
    guard = w.guard()
    session = cast(Session, w.mock if fault != "session" else Mock())
    context = w.context if fault != "context" else CustomerContext(str(uuid4()), str(uuid4()))
    binding = w.binding if fault != "binding" else replace(w.binding, client_id="other")
    capture = w.capture if fault != "capture" else replace(w.capture, family_id=uuid4())
    with pytest.raises(CentralIdentityUnavailableError, match="scope unavailable"):
        guard.assert_bound(session, context, binding, capture)


def test_central_guard_recovery_permit_cannot_be_replaced() -> None:
    w = World()
    guard = w.guard()
    guard.assert_recovery(w.permit)
    with pytest.raises(CentralIdentityUnavailableError, match="recovery scope"):
        guard.assert_recovery(replace(w.permit, generation=2))
