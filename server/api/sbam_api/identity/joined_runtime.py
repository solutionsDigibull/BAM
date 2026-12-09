"""Real-runtime wiring of the joined customer command (objective #3).

Everything here runs on ONE pooled restricted tenant COMMAND root, in the approved order:
C0 credential receipt -> R0/R1 captured and locked by the reviewed SECURITY DEFINER routine
`bam_auth.admission_capture_v1` -> tenant/user/binding guards -> lease/journal -> business/audit/outbox
-> one commit. No raw privilege on a global authority table is needed or granted.

The execution boundary and the recovery fence are TRUSTED infrastructure injected by the runtime
owner. The default boundary REJECTS; the isolated-environment boundary exists only so the path can be
proven on disposable databases and must be replaced by the independently reviewed production
boundary before activation (never make a production no-op).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.identity.repositories.central import CentralCapture
from sbam_api.identity.request_adapters import (
    CustomerAdapterUnavailableError,
    CustomerSessionPorts,
    prepare_customer_session,
)
from sbam_api.identity.session_policy import Binding, SessionRole
from sbam_api.identity.session_transactions import CustomerContext, RecoveryPermit
from sbam_api.tenancy.credential_receipt import acquire_credential_receipt, assert_credential_held

Clock = Callable[[], datetime]


@dataclass(frozen=True)
class RejectingBoundary:
    """Production default: the reviewed execution boundary is not enabled, so nothing runs."""

    def __call__(self, session: Session, context: CustomerContext) -> None:
        raise CustomerAdapterUnavailableError("customer execution boundary not enabled")


@dataclass(frozen=True)
class IsolatedEnvironmentBoundary:
    """Allows the guarded path ONLY on a session whose root already carries the exact C0 receipt of
    a pooled restricted COMMAND login for this tenant. Constructed explicitly by isolated-env wiring
    and tests; it is not a substitute for the independent review required before production."""

    acknowledged: str

    def __post_init__(self) -> None:
        if self.acknowledged != "isolated-environment-not-production":
            raise ValueError("isolated boundary requires its explicit acknowledgement")

    def __call__(self, session: Session, context: CustomerContext) -> None:
        # The credential receipt is checked separately (assert_credential_held); here we only
        # insist the root is a fixed restricted principal login of this tenant.
        binding = session.info.get("fixed_principal_binding")
        if binding is None or str(getattr(binding, "tenant_id", "")) != context.tenant_id:
            raise CustomerAdapterUnavailableError("customer execution boundary unavailable")


@dataclass(frozen=True)
class IsolatedRecoveryFence:
    """Stand-in for the externally leased recovery permit (acquired OUTSIDE SQL, never from a
    request). Isolated environments only: one short fixed deployment generation."""

    deployment_id: str = "local"  # the stamp admit_session_v1 writes on a lease
    generation: int = 1
    lifetime: timedelta = timedelta(seconds=30)

    def __call__(self, context: CustomerContext, clock: Clock) -> RecoveryPermit:
        return RecoveryPermit(context, self.deployment_id, self.generation, clock() + self.lifetime)


def capture_current(
    session: Session, *, user: CurrentUser, issuer: str
) -> tuple[CentralCapture, Binding, int]:
    """Take R0/R1 (to COMMIT) and return the CURRENT admission's capture for this caller. Fails closed
    (SBAUT) on any stale/revoked/expired state; the tenant is derived by the database from the login."""
    if user.tenant_id is None or user.session_id is None or user.client_id is None:
        raise CustomerAdapterUnavailableError("verified customer binding unavailable")
    row = session.execute(
        text(
            "SELECT issuer_id,principal_id,family_id,principal_epoch,family_generation,"
            "tenant_binding_revision,lease_id,client_id,grant_version "
            "FROM bam_auth.admission_capture_v1(:i,:s,:sid,:u)"
        ),
        {"i": issuer, "s": user.keycloak_sub, "sid": user.session_id, "u": user.user_id},
    ).one()
    if row.client_id != user.client_id:
        raise CustomerAdapterUnavailableError("verified customer binding unavailable")
    capture = CentralCapture(
        UUID(str(row.issuer_id)),
        UUID(str(row.principal_id)),
        UUID(str(row.family_id)),
        int(row.principal_epoch),
        int(row.family_generation),
    )
    binding = Binding(
        issuer,
        user.keycloak_sub,
        user.session_id,
        str(row.lease_id),
        row.client_id,
        str(user.tenant_id),
        int(row.grant_version),
    )
    return capture, binding, int(row.tenant_binding_revision)


def open_customer_command(
    session: Session,
    *,
    user: CurrentUser,
    issuer: str,
    required_role: SessionRole,
    boundary: Callable[[Session, CustomerContext], None],
    fence: Callable[[CustomerContext, Clock], RecoveryPermit],
    clock: Clock = lambda: datetime.now(UTC),
    project_id: UUID | None = None,
) -> CustomerSessionPorts:
    """Fresh pooled COMMAND root -> one-use ports. The caller owns rollback on any exception."""
    if user.tenant_id is None:
        raise CustomerAdapterUnavailableError("verified customer binding unavailable")
    context = CustomerContext(
        str(user.user_id), str(user.tenant_id), None if project_id is None else str(project_id)
    )
    boundary(session, context)  # default-reject BEFORE any SQL, including C0
    fixed = session.info.get("fixed_principal_binding")
    if fixed is None:
        raise CustomerAdapterUnavailableError("customer credential root unavailable")
    session.connection()  # begin the ONE root before C0, exactly like the ordered write guard
    acquire_credential_receipt(session, fixed)
    capture, binding, revision = capture_current(session, user=user, issuer=issuer)
    return prepare_customer_session(
        session,
        user=user,
        context=context,
        binding=binding,
        capture=capture,
        tenant_binding_revision=revision,
        required_role=required_role,
        permit=fence(context, clock),
        assert_execution_boundary_held=boundary,
        assert_credential_held=assert_credential_held,
        clock=clock,
        routine_locked_central=True,
    )


@dataclass(frozen=True)
class JoinedCommandRuntime:
    """Per-app wiring (`app.state.joined_commands`). ABSENT by default: routes keep their current
    guarded path. Presence is an explicit operator decision for an environment whose execution
    boundary and recovery fence have been reviewed (or an isolated environment)."""

    sessions: object  # RoutedSessions: for_tenant(tenant_id, PrincipalPurpose) -> Session
    issuer: str
    boundary: Callable[[Session, CustomerContext], None]
    fence: Callable[[CustomerContext, Clock], RecoveryPermit]
    clock: Clock = lambda: datetime.now(UTC)

    def open(
        self, user: CurrentUser, role: SessionRole, project_id: UUID | None = None
    ) -> tuple[Session, CustomerSessionPorts]:
        from sbam_api.tenancy.principal_sessions import PrincipalPurpose

        if user.tenant_id is None:
            raise CustomerAdapterUnavailableError("verified customer binding unavailable")
        session = self.sessions.for_tenant(user.tenant_id, PrincipalPurpose.COMMAND)  # type: ignore[attr-defined]
        try:
            ports = open_customer_command(
                session,
                user=user,
                issuer=self.issuer,
                required_role=role,
                boundary=self.boundary,
                fence=self.fence,
                clock=self.clock,
                project_id=project_id,
            )
        except BaseException:
            session.rollback()
            session.close()
            raise
        return session, ports
