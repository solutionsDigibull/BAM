"""Disabled single-authority ports for HTTP owners; no transport parsing or SQL grants.

Adopt an already verified root. The injected execution/C0 assertions are trusted
infrastructure, never request values or permissive defaults. They must assert held state,
not acquire another role/connection or call a broker while authority locks are held.
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TypeVar

from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.identity.assurance import require_assurance
from sbam_api.identity.authentication_commit import (
    AuthenticationCommitOwner,
    AuthenticationCommitReceipt,
)
from sbam_api.identity.enrollment import FullAuthenticationProof
from sbam_api.identity.joined_commands import CommandReceipt, JoinedCustomerCommand
from sbam_api.identity.repositories.central import CentralCapture, CentralIdentityGuard
from sbam_api.identity.repositories.customer_authority import CustomerAuthorityGuard
from sbam_api.identity.repositories.enrollment import GuardedFirstEnrollment
from sbam_api.identity.repositories.reauthentication import (
    GuardedReauthentication,
    ReplacementTarget,
)
from sbam_api.identity.repositories.session import GuardedSessionReader
from sbam_api.identity.repositories.step_up import GuardedStepUp, StepUpTarget
from sbam_api.identity.session_policy import Binding, SessionRole
from sbam_api.identity.session_transactions import (
    CustomerContext,
    Operation,
    RecoveryPermit,
    Request,
    Result,
)

T = TypeVar("T")


class CustomerAdapterUnavailableError(RuntimeError):
    """Fixed internal refusal; HTTP owner maps to its existing fail-closed response."""


@dataclass
class CustomerSessionPorts:
    """One already-guarded root, consumed by ONE security or business command.

    A preliminary admission commit is not authority for later business. Start a fresh
    verified root and rebuild these guards for the business command; keep that root
    through its business/audit/outbox commit. No HTTP/cookie publication is performed.
    """

    session: Session = field(repr=False)
    user: CurrentUser = field(repr=False)
    context: CustomerContext
    binding: Binding
    capture: CentralCapture
    tenant_binding_revision: int
    authority: CustomerAuthorityGuard = field(repr=False)
    reader: GuardedSessionReader = field(repr=False)
    permit: RecoveryPermit
    clock: Callable[[], datetime] = field(repr=False)
    _used: bool = field(default=False, init=False)

    def _take(self) -> None:
        if self._used:
            raise CustomerAdapterUnavailableError("customer transaction already consumed")
        self._used = True
        self.authority.assert_held(self.session, self.context)
        self.authority.assert_recovery(self.session, self.context, self.permit)
        self.authority.assert_login_user(self.session, self.context, self.user)

    def _request(self, request: Request) -> None:
        if request.context != self.context or request.binding != self.binding:
            raise CustomerAdapterUnavailableError("customer request binding unavailable")

    def command(
        self,
        request: Request,
        business: Callable[[Session], T],
        *,
        command_digest: str,
        retain_until: datetime,
        audit: Callable[[Session, Request, Result], None],
    ) -> CommandReceipt[T]:
        self._take()
        self._request(request)
        return JoinedCustomerCommand(
            self.session,
            self.authority,
            self.reader,
            self.permit,
            clock=self.clock,
            audit=audit,
        ).execute(request, business, retain_until=retain_until, command_digest=command_digest)

    def admit(
        self,
        request: Request,
        *,
        retain_until: datetime,
        audit: Callable[[Session, Request, Result], None],
    ) -> CommandReceipt[None]:
        """Ordinary access: unknown lease denies; no callback enrollment or business effect.

        This is a security-only request check. Even a committed ALLOW is NOT a capability
        for a subsequent handler transaction. Mutating handlers must use command().
        """
        if request.operation != Operation.EVALUATE:
            raise CustomerAdapterUnavailableError("ordinary admission operation unavailable")
        return self.command(
            request,
            lambda _: None,
            retain_until=retain_until,
            audit=audit,
            command_digest=hashlib.sha256(b"customer-admission-check-v1").hexdigest(),
        )

    def _proof(self, proof: FullAuthenticationProof) -> None:
        if (
            proof.context != self.context
            or proof.binding != self.binding
            or proof.user != self.user
        ):
            raise CustomerAdapterUnavailableError("customer callback binding unavailable")

    def first_login(
        self,
        proof: FullAuthenticationProof,
        *,
        retain_until: datetime,
    ) -> AuthenticationCommitReceipt:
        self._take()
        self._proof(proof)
        return AuthenticationCommitOwner(
            self.session,
            proof,
            self.authority,
            self.permit,
            clock=self.clock,
        ).execute(
            lambda session: GuardedFirstEnrollment(
                session,
                proof,
                self.authority,
                self.permit,
                clock=self.clock,
            ).stage(
                self.capture,
                tenant_binding_revision=self.tenant_binding_revision,
                retain_until=retain_until,
            )
        )

    def reauthenticate(
        self,
        proof: FullAuthenticationProof,
        target: ReplacementTarget,
        *,
        retain_until: datetime,
    ) -> AuthenticationCommitReceipt:
        self._take()
        self._proof(proof)
        return AuthenticationCommitOwner(
            self.session,
            proof,
            self.authority,
            self.permit,
            clock=self.clock,
        ).execute(
            lambda session: GuardedReauthentication(
                session,
                proof,
                self.authority,
                self.permit,
                clock=self.clock,
            ).stage(
                target,
                self.capture,
                tenant_binding_revision=self.tenant_binding_revision,
                retain_until=retain_until,
            )
        )

    def step_up(
        self,
        proof: FullAuthenticationProof,
        target: StepUpTarget,
        *,
        retain_until: datetime,
    ) -> AuthenticationCommitReceipt:
        self._take()
        self._proof(proof)
        return AuthenticationCommitOwner(
            self.session,
            proof,
            self.authority,
            self.permit,
            clock=self.clock,
        ).execute(
            lambda session: GuardedStepUp(
                session,
                proof,
                self.authority,
                self.permit,
                clock=self.clock,
            ).stage(target, retain_until=retain_until)
        )


def prepare_customer_session(
    session: Session,
    *,
    user: CurrentUser,
    context: CustomerContext,
    binding: Binding,
    capture: CentralCapture,
    tenant_binding_revision: int,
    required_role: SessionRole,
    permit: RecoveryPermit,
    assert_execution_boundary_held: Callable[[Session, CustomerContext], None],
    assert_credential_held: Callable[[Session, CustomerContext], None],
    clock: Callable[[], datetime],
    routine_locked_central: bool = False,
) -> CustomerSessionPorts:
    """C0 -> R0 -> R2-R4, before any admission/lease/domain locks.

    The Session may come from a pool or PrincipalSessions.open: it MUST already have
    the actual authenticated mapping SHARE lock in this exact root. No new begin(),
    rollback/commit, credentials or provider calls occur in this factory. A pooled
    session.info dictionary is bookkeeping, not proof of C0 or command authority.

    A tenant COMMAND login alone is insufficient for raw central/critical ORM access.
    The execution assertion must reject until an independently reviewed SQL/role boundary
    actually allows this guarded execution. Do not implement it as a production no-op.
    """
    if (
        not isinstance(required_role, SessionRole)
        or required_role not in (SessionRole.FDE, SessionRole.ADMIN, SessionRole.ANY)
        or user.tenant_id is None
        or str(user.user_id) != context.actor_id
        or str(user.tenant_id) != context.tenant_id
        or binding.tenant_id != context.tenant_id
        or binding.subject != user.keycloak_sub
        or binding.keycloak_sid != user.session_id
        or binding.client_id != user.client_id
        or (
            not (SessionRole.FDE.value in user.roles or SessionRole.ADMIN.value in user.roles)
            if required_role is SessionRole.ANY
            else required_role.value not in user.roles
        )
        or type(tenant_binding_revision) is not int
        or tenant_binding_revision < 1
        or permit.context != context
    ):
        raise CustomerAdapterUnavailableError("verified customer binding unavailable")
    require_assurance(
        user, minimum=2 if required_role is SessionRole.ADMIN else 1, max_age=None, now=clock()
    )

    def held(current: Session, scope: CustomerContext) -> None:
        if current is not session or scope != context:
            raise CustomerAdapterUnavailableError("customer credential root unavailable")
        assert_execution_boundary_held(current, scope)
        assert_credential_held(current, scope)

    # Fail before central SQL if the selected execution boundary is not enabled.
    held(session, context)
    central = CentralIdentityGuard(
        session,
        context,
        binding,
        capture,
        permit,
        assert_credential_held=held,
        clock=clock,
        routine_locked=routine_locked_central,
    )
    authority = CustomerAuthorityGuard(
        session,
        context,
        binding,
        capture,
        central,
        tenant_binding_revision=tenant_binding_revision,
        verified_token_roles=user.roles,
        required_role=required_role,
    )
    authority.assert_login_user(session, context, user)
    reader = GuardedSessionReader(session, context, authority)
    return CustomerSessionPorts(
        session,
        user,
        context,
        binding,
        capture,
        tenant_binding_revision,
        authority,
        reader,
        permit,
        clock,
    )
