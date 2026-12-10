"""Central identity subguard; not tenant/grant or business authorization.

Adopts an existing verified root transaction. C0 must already be held; recovery permit
acquisition is outside SQL. No begin/commit, provider calls, enrollment or route wiring.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from sbam_api.identity.central_models import (
    GlobalPrincipal,
    GlobalSessionFamily,
    IdentityIssuer,
    PrincipalIdentity,
)
from sbam_api.identity.session_policy import Binding
from sbam_api.identity.session_transactions import CustomerContext, RecoveryPermit

MODELS = (IdentityIssuer, GlobalPrincipal, PrincipalIdentity, GlobalSessionFamily)


class CentralIdentityUnavailableError(RuntimeError):
    """Fixed diagnostic; caller retains rollback responsibility."""


@dataclass(frozen=True)
class CentralCapture:
    issuer_id: UUID
    principal_id: UUID
    family_id: UUID
    principal_epoch: int
    family_generation: int

    def __post_init__(self) -> None:
        if any(
            not isinstance(value, UUID) or not value.int
            for value in (self.issuer_id, self.principal_id, self.family_id)
        ) or any(
            type(value) is not int or value < 1
            for value in (self.principal_epoch, self.family_generation)
        ):
            raise ValueError("invalid central identity capture")


class CentralIdentityGuard:
    """Acquire R0 only, before tenant/project/grant/session locks.

    Credential checker asserts already-held exact C0; it must not acquire or call a
    provider. Writers must participate in the lock protocol. This deliberately does
    not implement the complete AuthorityReadGuard or return an ALLOW capability.
    """

    def __init__(
        self,
        session: Session,
        context: CustomerContext,
        binding: Binding,
        capture: CentralCapture,
        permit: RecoveryPermit,
        *,
        assert_credential_held: Callable[[Session, CustomerContext], None],
        clock: Callable[[], datetime],
        routine_locked: bool = False,
    ) -> None:
        """`routine_locked=True`: the restricted tenant COMMAND login has no privilege on the global
        issuer/principal/identity/family tables, so R0/R1 were ALREADY taken and
        verified FOR SHARE (to
        COMMIT, on this exact root) by the reviewed SECURITY DEFINER routines `hold_central_v1` +
        `admission_capture_v1` (`identity/joined_runtime.py`). No raw central read is attempted."""
        self._session, self._context = session, context
        self._binding, self._capture = binding, capture
        self._transaction, self._bind = session.get_transaction(), session.get_bind()
        self._permit, self._clock = permit, clock
        self._credential = assert_credential_held
        self._last_time: datetime | None = None
        self._closed, self._held = False, False
        if binding.tenant_id != context.tenant_id or permit.context != context:
            raise CentralIdentityUnavailableError("central identity scope unavailable")
        self._check()
        if routine_locked:
            self._held = True
            return
        statements = (
            select(IdentityIssuer).where(IdentityIssuer.issuer_id == capture.issuer_id),
            select(GlobalPrincipal).where(GlobalPrincipal.principal_id == capture.principal_id),
            select(PrincipalIdentity).where(
                PrincipalIdentity.issuer_id == capture.issuer_id,
                PrincipalIdentity.subject == binding.subject,
            ),
            select(GlobalSessionFamily).where(
                GlobalSessionFamily.family_id == capture.family_id,
                GlobalSessionFamily.principal_id == capture.principal_id,
                GlobalSessionFamily.issuer_id == capture.issuer_id,
            ),
        )
        rows = []
        for statement in statements:
            self._check()
            with session.no_autoflush:
                row = session.scalar(
                    statement.with_for_update(read=True).execution_options(populate_existing=True)
                )
            self._check()
            if row is None:
                raise CentralIdentityUnavailableError("central identity unavailable")
            rows.append(row)
        issuer, principal, identity, family = rows
        if not (
            isinstance(issuer, IdentityIssuer)
            and isinstance(principal, GlobalPrincipal)
            and isinstance(identity, PrincipalIdentity)
            and isinstance(family, GlobalSessionFamily)
        ):
            raise CentralIdentityUnavailableError("central identity unavailable")
        if (
            issuer.lifecycle != "ACTIVE"
            or issuer.issuer_uri != binding.issuer
            or principal.account_state != "ACTIVE"
            or principal.principal_security_epoch != capture.principal_epoch
            or identity.binding_state != "ACTIVE"
            or identity.principal_id != capture.principal_id
            or identity.verified_at is None
            or not identity.evidence_ref
            or family.state != "ACTIVE"
            or family.family_generation != capture.family_generation
            or family.subject != binding.subject
            or family.keycloak_sid != binding.keycloak_sid
        ):
            raise CentralIdentityUnavailableError("central identity unavailable")
        self._held = True

    def _structural(self) -> None:
        session = self._session
        if (
            self._closed
            or self._transaction is None
            or session.get_transaction() is not self._transaction
            or not session.in_transaction()
            or session.in_nested_transaction()
            or not session.is_active
            or session.get_bind() is not self._bind
            or self._bind.dialect.name != "postgresql"
            or session.new
            or session.dirty
            or session.deleted
            or any(session.get_bind(mapper=model) is not self._bind for model in MODELS)
        ):
            raise CentralIdentityUnavailableError("central identity transaction unavailable")

    def _check(self) -> None:
        self._structural()
        self._credential(self._session, self._context)
        self._structural()
        now = self._clock()
        if (
            not isinstance(now, datetime)
            or now.utcoffset() is None
            or (self._last_time is not None and now < self._last_time)
            or not timedelta(0) < self._permit.valid_until - now <= timedelta(seconds=60)
        ):
            raise CentralIdentityUnavailableError("central identity recovery fence unavailable")
        self._last_time = now.astimezone(UTC)

    def assert_held(self) -> None:
        self._check()
        if not self._held:
            raise CentralIdentityUnavailableError("central identity guard unavailable")

    def assert_bound(
        self,
        session: Session,
        context: CustomerContext,
        binding: Binding,
        capture: CentralCapture,
    ) -> None:
        """Compose only into the exact same root, caller and captured identity."""
        self.assert_held()
        if (
            session is not self._session
            or context != self._context
            or binding != self._binding
            or capture != self._capture
        ):
            raise CentralIdentityUnavailableError("central identity scope unavailable")

    def assert_recovery(self, permit: RecoveryPermit) -> None:
        self.assert_held()
        if permit != self._permit:
            raise CentralIdentityUnavailableError("central recovery scope unavailable")

    def close(self) -> None:
        """Invalidate handle only; caller owns rollback and actual lock release."""
        self._closed = True
