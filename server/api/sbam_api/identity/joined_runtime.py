# ruff: noqa: E501
"""Real-runtime wiring of the joined customer command (objective #3).

Everything here runs on ONE pooled restricted tenant COMMAND root, in the approved order:
C0 credential receipt -> R0/R1 captured and locked by the reviewed SECURITY DEFINER routine
`bam_auth.admission_capture_v1` -> tenant/user/binding guards -> lease/journal ->
business/audit/outbox -> one commit. No raw privilege on a global authority table is needed or granted.

The execution boundary and the recovery fence are TRUSTED infrastructure injected by the runtime
owner. The default boundary REJECTS; the isolated-environment boundary exists only so the
path can be proven on disposable databases and must be replaced by the independently reviewed production
boundary before activation (never make a production no-op).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.identity.repositories import central_authority as central
from sbam_api.identity.repositories.central import CentralCapture
from sbam_api.identity.request_adapters import (
    CustomerAdapterUnavailableError,
    CustomerSessionPorts,
    prepare_customer_session,
)
from sbam_api.identity.session_policy import Binding, SessionRole
from sbam_api.identity.session_transactions import CustomerContext, RecoveryPermit
from sbam_api.tenancy.credential_receipt import acquire_credential_receipt, assert_credential_held
from sbam_api.tenancy.principal_sessions import PrincipalPurpose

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
    (SBAUT) on any stale/revoked/expired state; the tenant is derived by the database from the login.
    """
    if user.tenant_id is None or user.session_id is None or user.client_id is None:
        raise CustomerAdapterUnavailableError("verified customer binding unavailable")
    row = central.admission_capture(
        session, issuer=issuer, subject=user.keycloak_sub, sid=user.session_id, user_id=user.user_id
    )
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
    fixed = session.info.get("fixed_principal_binding")
    if fixed is None:
        raise CustomerAdapterUnavailableError("customer credential root unavailable")
    session.connection()  # begin the ONE root before C0, exactly like the ordered write guard
    acquire_credential_receipt(session, fixed)
    boundary(session, context)  # reject BEFORE any authority SQL (R0/R1 capture, guards)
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
    require_app_lease: bool = (
        False  # BFF-forwarded lease must equal the authority's (AUTH-SEL-2 #1)
    )

    def current_app_lease(self, user: CurrentUser) -> str:
        """BFF bootstrap: the server-owned lease id of THIS verified session (read; commits nothing).
        Same ordered prefix as a command (C0 -> boundary -> R0/R1 capture) on a fresh COMMAND root.
        """
        from sbam_api.tenancy.principal_sessions import PrincipalPurpose

        if user.tenant_id is None:
            raise CustomerAdapterUnavailableError("verified customer binding unavailable")
        session = self.sessions.for_tenant(user.tenant_id, PrincipalPurpose.COMMAND)  # type: ignore[attr-defined]
        try:
            fixed = session.info.get("fixed_principal_binding")
            if fixed is None:
                raise CustomerAdapterUnavailableError("customer credential root unavailable")
            context = CustomerContext(str(user.user_id), str(user.tenant_id))
            session.connection()
            acquire_credential_receipt(session, fixed)
            self.boundary(session, context)
            _, binding, _ = capture_current(session, user=user, issuer=self.issuer)
            return binding.lease_id
        finally:
            session.rollback()
            session.close()

    def open(
        self,
        user: CurrentUser,
        role: SessionRole,
        project_id: UUID | None = None,
        purpose: PrincipalPurpose = PrincipalPurpose.COMMAND,
    ) -> tuple[Session, CustomerSessionPorts]:
        """`purpose`: COMMAND (default) or PRIVATE (the private actor stores: a private write is
        atomic with the caller's current session authority). No other purpose runs a joined
        command."""
        if purpose not in (PrincipalPurpose.COMMAND, PrincipalPurpose.PRIVATE):
            raise CustomerAdapterUnavailableError("purpose cannot run a joined command")
        if user.tenant_id is None:
            raise CustomerAdapterUnavailableError("verified customer binding unavailable")
        session = self.sessions.for_tenant(user.tenant_id, purpose)  # type: ignore[attr-defined]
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
            if self.require_app_lease:
                from sbam_api.core.joined_mode import app_lease_var

                supplied = app_lease_var.get()
                if supplied is None or supplied != ports.binding.lease_id:
                    raise CustomerAdapterUnavailableError("app lease unavailable")
        except BaseException:
            session.rollback()
            session.close()
            raise
        return session, ports


class _LazySessions:
    """Resolves the app's routed sessionmaker on first use (tests/lifespan may set it later)."""

    def __init__(self, state: object) -> None:
        self._state = state

    def for_tenant(self, tenant_id: UUID, purpose: object) -> Session:
        from sbam_api.db.session import app_sessions

        return app_sessions(self._state).for_tenant(tenant_id, purpose)  # type: ignore[arg-type,attr-defined,no-any-return]


def build_required_runtime(state: object, settings: object) -> JoinedCommandRuntime:
    """FAIL-CLOSED production wiring: refuse to start unless every prerequisite is configured."""
    from sbam_api.identity.production_boundary import (
        DatabaseExecutionBoundary,
        FileLeaseRecoveryFence,
    )

    if getattr(settings, "db_routing", "off") != "on":
        raise RuntimeError("joined_commands=required needs db_routing=on")
    lease = getattr(settings, "recovery_lease_path", None)
    if lease is None:
        raise RuntimeError("joined_commands=required needs recovery_lease_path")
    issuer = str(getattr(settings, "keycloak_issuer", "") or "")
    if not issuer:
        raise RuntimeError("joined_commands=required needs keycloak_issuer")
    return JoinedCommandRuntime(
        _LazySessions(state),
        issuer,
        DatabaseExecutionBoundary(),
        FileLeaseRecoveryFence(lease),
        require_app_lease=True,
    )
