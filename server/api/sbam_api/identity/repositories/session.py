"""Scoped locked reads behind an explicit authority guard; disabled, no writes/commit.

The required guard is trusted adapter infrastructure, never a caller-supplied HTTP value.
It must hold compatible authority locks and verify the actual execution role/context.
This reader does not implement that provider or prove current writer participation.
"""

from typing import Protocol, TypeVar
from uuid import UUID

from sqlalchemy import Select
from sqlalchemy.orm import Session

from sbam_api.db.repository import TenantContext, TenantScopedRepository
from sbam_api.identity.session_models import (
    CustomerAdmission,
    CustomerSessionLease,
    CustomerSessionOperation,
)
from sbam_api.identity.session_policy import Binding
from sbam_api.identity.session_sql import decode_journal, decode_snapshot
from sbam_api.identity.session_transactions import CustomerContext, Journal, SessionSnapshot

T = TypeVar("T")


class _Admissions(TenantScopedRepository[CustomerAdmission]):
    model = CustomerAdmission


class _Leases(TenantScopedRepository[CustomerSessionLease]):
    model = CustomerSessionLease


class _Operations(TenantScopedRepository[CustomerSessionOperation]):
    model = CustomerSessionOperation


class AuthorityReadGuard(Protocol):
    def assert_held(self, session: Session, context: CustomerContext) -> None:
        """Refuse unless exact role/context/current-authority guards remain held.

        Must not acquire later parent locks or call providers/remote services. A no-op
        implementation is not a production guard and is used only in synthetic tests.
        """
        ...

    def assert_admission(
        self, session: Session, context: CustomerContext, admission: CustomerAdmission
    ) -> None:
        """Match locked enrollment captures to held current identity/binding guards."""
        ...


class GuardedSessionReader:
    def __init__(
        self, session: Session, context: CustomerContext, guard: AuthorityReadGuard
    ) -> None:
        self._session, self._context, self._guard = session, context, guard
        self._transaction = session.get_transaction()
        self._bind = session.get_bind()
        self._closed = False
        self._loaded: SessionSnapshot | None = None
        self._tenant, self._actor = UUID(context.tenant_id), UUID(context.actor_id)
        self._context_key = (
            "tenant" if context.project_id is None else "project:" + str(UUID(context.project_id))
        )
        self._check()
        scope = TenantContext(self._tenant)
        self._admissions = _Admissions(session, scope)
        self._leases = _Leases(session, scope)
        self._operations = _Operations(session, scope)

    def _structural_check(self) -> None:
        if (
            self._closed
            or self._transaction is None
            or self._session.get_transaction() is not self._transaction
            or not self._session.in_transaction()
            or self._session.in_nested_transaction()
            or not self._session.is_active
            or self._session.get_bind() is not self._bind
            or self._bind.dialect.name != "postgresql"
            or any(
                self._session.get_bind(mapper=model) is not self._bind
                for model in (CustomerAdmission, CustomerSessionLease, CustomerSessionOperation)
            )
            or self._session.info.get("tenant_id") != self._tenant
            or self._session.info.get("rls_bypass")
            or self._session.new
            or self._session.dirty
            or self._session.deleted
        ):
            raise ValueError("session authority transaction unavailable")

    def _check(self) -> None:
        self._structural_check()
        self._guard.assert_held(self._session, self._context)
        # The guard itself cannot change the transaction, bind, scope or pending state.
        self._structural_check()

    def _scalar(self, statement: Select[tuple[T]]) -> T | None:
        self._check()
        # A read cannot flush an unrelated caller's pending business/identity objects.
        with self._session.no_autoflush:
            result = self._session.scalar(statement.execution_options(populate_existing=True))
        self._check()
        return result

    def lookup(self, operation_id: str) -> Journal | None:
        """Committed immutable history only; decoder returns nonauthorizing REPLAY.

        Actual journal immutability/commit isolation still requires PostgreSQL grants
        and adapter proof. Cross-context operation reuse is refused by the decoder.
        """
        row = self._scalar(
            self._operations._scoped(include_deleted=True).where(
                CustomerSessionOperation.actor_id == self._actor,
                CustomerSessionOperation.operation_id == operation_id,
            )
        )
        return None if row is None else decode_journal(row, self._context, operation_id)

    def load(self, binding: Binding) -> SessionSnapshot | None:
        self._loaded = None
        if binding.tenant_id != self._context.tenant_id:
            self._check()
            return None
        lease_id = UUID(binding.lease_id)
        # Peek only the parent locator, then acquire admission before lease. The
        # second scoped read rechecks the locator instead of trusting the old peek.
        lease_scope = (
            CustomerSessionLease.tenant_id == self._tenant,
            CustomerSessionLease.actor_id == self._actor,
            CustomerSessionLease.id == lease_id,
            CustomerSessionLease.client_id == binding.client_id,
            CustomerSessionLease.context_key == self._context_key,
        )
        admission_id = self._scalar(
            self._leases._scoped(include_deleted=True)
            .with_only_columns(CustomerSessionLease.admission_id)
            .where(*lease_scope)
        )
        if admission_id is None:
            return None  # never enroll a missing/foreign record
        admission = self._scalar(
            self._admissions._scoped(include_deleted=True)
            .where(
                CustomerAdmission.tenant_id == self._tenant,
                CustomerAdmission.actor_id == self._actor,
                CustomerAdmission.id == admission_id,
                CustomerAdmission.issuer == binding.issuer,
                CustomerAdmission.subject == binding.subject,
                CustomerAdmission.keycloak_sid == binding.keycloak_sid,
            )
            .with_for_update()
        )
        if admission is None:
            return None
        self._guard.assert_admission(self._session, self._context, admission)
        self._check()
        row = self._scalar(
            self._leases._scoped(include_deleted=True)
            .where(*lease_scope, CustomerSessionLease.admission_id == admission.id)
            .with_for_update()
        )
        if row is None:
            return None
        state = decode_snapshot(admission, row, self._context)
        self._loaded = state if state.lease.binding == binding else None
        return self._loaded

    def assert_loaded(
        self, session: Session, context: CustomerContext, state: SessionSnapshot
    ) -> None:
        """Require the exact snapshot read under this handle's admission/lease locks."""
        self._check()
        if session is not self._session or context != self._context or state != self._loaded:
            raise ValueError("session locked snapshot unavailable")

    def close(self) -> None:
        """Invalidate reader only; transaction owner still owns rollback/commit/close.

        This does not release authority locks or make a connection safe for reuse.
        """
        self._closed = True
