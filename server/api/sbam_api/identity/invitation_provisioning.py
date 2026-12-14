"""One accepted FDE invitation checkpoint; no HTTP/scheduler registration (#1384).

All provider calls run after closing the claim transaction. The caller supplies a trusted
scope; a later activity will resolve it from the operation ID, never from recipient input.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from pydantic import ValidationError
from sbam_contracts.account_approval import PrivilegedAccountIntent
from sbam_contracts.invitations import InvitationCreate
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.db.repository import TenantContext
from sbam_api.email_policy import service as email_policy
from sbam_api.identity.models import Tenant, User
from sbam_api.identity.provisioning_mirror_repository import (
    LeaseFaultError,
    RoutineMirror,
    SessionFactory,
    advisory_tenant_lock,
)
from sbam_api.identity.provisioning_models import ProvisioningOperation
from sbam_api.identity.provisioning_provider import (
    ProvisioningConflictError,
    ProvisioningProvider,
    ProvisioningTarget,
    ProvisioningUnavailableError,
)
from sbam_api.identity.provisioning_repository import NEXT, ProvisioningRepository
from sbam_api.identity.repository import UserRepository
from sbam_api.invitations.repository import InvitationRepository

LEASE = timedelta(minutes=2)


class ExecutionRefusedError(Exception):
    def __init__(self) -> None:
        super().__init__("PROVISIONING_REFUSED")


def _source(session: Session, ctx: TenantContext, row: ProvisioningOperation) -> ProvisioningTarget:
    tenant = session.get(Tenant, ctx.tenant_id, with_for_update=True)
    # The initial scoped peek can predate a lock wait. Refresh its checkpoint before
    # deciding whether this stage must validate an already prepared local mirror.
    current = session.scalar(
        ProvisioningRepository(session, ctx)
        ._scoped()
        .where(ProvisioningOperation.id == row.id)
        .execution_options(populate_existing=True)
    )
    if current is None:
        raise ExecutionRefusedError()
    invitation = InvitationRepository(session, ctx).get(row.source_id)
    try:
        body = InvitationCreate.model_validate(row.request_snapshot)
        actor = UserRepository(session, ctx).get(UUID(row.created_by or ""))
        if (
            row.source_kind != "INVITATION"
            or row.tenant_id != ctx.tenant_id
            or invitation is None
            or invitation.state != "ACCEPTED"
            or invitation.accepted_at is None
            or invitation.created_by != row.created_by
            or invitation.email != body.email.lower()
            or invitation.roles != ["sbam-fde"]
            or body.roles != ["sbam-fde"]
            or tenant is None
            or tenant.status != "ACTIVE"
            or actor is None
            or actor.keycloak_sub != row.created_by
            or actor.status != "ACTIVE"
            or "sbam-admin" not in actor.portal_roles
            or actor.idp_sync_pending_at is not None
            or tenant.keycloak_org_id is None
        ):
            raise ExecutionRefusedError()
        # tenant email-domain policy, re-checked at every stage (an ineligible address never activates)
        if not email_policy.activation_allowed(session, ctx.tenant_id, invitation.email):
            raise ExecutionRefusedError()
        return ProvisioningTarget(
            row.ownership_marker,
            invitation.email,
            ("sbam-fde",),
            ctx.tenant_id,
            UUID(tenant.keycloak_org_id),
        )
    except (ValueError, ValidationError):
        raise ExecutionRefusedError() from None


def _audit(session: Session, row: ProvisioningOperation, action: str) -> None:
    record(
        session,
        tenant_id=row.tenant_id,
        actor_id="system",
        action=action,
        entity_type="identity_provisioning",
        entity_id=str(row.id),
        correlation_id=f"provisioning:{row.id}",
        after={"state": row.state, "checkpoint": row.checkpoint, "fence": row.lease_fence},
    )


def _mirror(
    session: Session,
    ctx: TenantContext,
    row: ProvisioningOperation,
    target: ProvisioningTarget,
    subject: str,
    *,
    create: bool,
) -> User:
    repo = UserRepository(session, ctx)
    user = repo.get(UUID(subject))
    if user is None and create:
        user = repo.add(
            User(
                id=UUID(subject),
                keycloak_sub=subject,
                email=target.email,
                portal_roles=list(target.roles),
                status="INVITED",
                created_by=row.created_by,
            )
        )
    if (
        user is None
        or user.keycloak_sub != subject
        or user.email != target.email
        or user.created_by != row.created_by
        or user.portal_roles != list(target.roles)
        or user.status not in {"INVITED", "ACTIVE"}
        or user.idp_sync_pending_at is not None
    ):
        raise ExecutionRefusedError()
    return user


def _reject(
    session: Session,
    ctx: TenantContext,
    row: ProvisioningOperation,
    target: ProvisioningTarget,
    now: datetime,
) -> None:
    # Activation may have succeeded remotely while authority was revoked. Deny the locally
    # owned, not-yet-checkpointed membership and let the existing IdP-sync relay disable it.
    if row.state == "PREPARED" and row.idp_subject:
        user = UserRepository(session, ctx).get(UUID(row.idp_subject))
        if (
            user is not None
            and user.keycloak_sub == row.idp_subject
            and user.email == target.email
            and user.created_by == row.created_by
            and user.portal_roles == list(target.roles)
        ):
            old_status = user.status
            user.status = "DEACTIVATED"
            record(
                session,
                tenant_id=ctx.tenant_id,
                actor_id="system",
                action="USER_DEACTIVATED",
                entity_type="user",
                entity_id=str(user.id),
                correlation_id=f"provisioning:{row.id}",
                before={"status": old_status},
                after={"status": "DEACTIVATED", "reason": "PROVISIONING_REFUSED"},
            )
            if user.idp_sync_pending_at is None:
                user.idp_synced_roles = list(user.portal_roles)
                user.idp_sync_pending_at = now
    row.state = "FAILED"
    row.last_error_code = "AUTHORIZATION_REVOKED"
    row.lease_owner = None
    row.lease_until = None
    _audit(session, row, "PROVISIONING_REFUSED")


def _commit(session: Session, clock: Callable[[], datetime], deadline: datetime) -> bool:
    # Flush any blocking writes first. The operation row lock stays held until commit/rollback;
    # no stale timestamp captured before validation may authorize publication.
    session.flush()
    if clock() >= deadline:
        return False
    session.commit()
    return True


def _lease_under_tenant(
    session: Session,
    ctx: TenantContext,
    repo: ProvisioningRepository,
    operation_id: UUID,
    *,
    owner: UUID,
    fence: int,
    clock: Callable[[], datetime],
    advisory: bool = False,
) -> ProvisioningOperation | None:
    # Every fresh transaction, including after rollback, takes tenant before operation. The JOB
    # principal has no UPDATE on `tenants`: it serializes on a transaction advisory lock instead.
    if advisory:
        advisory_tenant_lock(session, ctx.tenant_id)
    else:
        session.get(Tenant, ctx.tenant_id, with_for_update=True, populate_existing=True)
    row = repo._leased(operation_id, owner=owner, fence=fence, now=clock())
    if row is None or row.lease_until is None:
        return None
    # Operation acquisition can also block; recheck its deadline after that wait.
    deadline = row.lease_until
    if deadline.tzinfo is None:  # SQLite fixtures drop UTC's offset.
        deadline = deadline.replace(tzinfo=UTC)
    return row if clock() < deadline else None


def _routine_target(
    session: Session, ctx: TenantContext, row: ProvisioningOperation
) -> ProvisioningTarget:
    """The provider target from the operation's immutable snapshot and the tenant's organization. No
    invitation, approval or user row is read here: the routines are the authority and re-check them
    on every call. An APPROVAL operation can only ever name the literal `sbam-admin`."""
    tenant = session.get(Tenant, ctx.tenant_id)
    try:
        if (
            row.tenant_id != ctx.tenant_id
            or tenant is None
            or tenant.status != "ACTIVE"
            or tenant.keycloak_org_id is None
        ):
            raise ExecutionRefusedError()
        if row.source_kind == "APPROVAL":
            intent = PrivilegedAccountIntent.model_validate(row.request_snapshot)
            if intent.target_role != "sbam-admin" or intent.tenant_id != ctx.tenant_id:
                raise ExecutionRefusedError()
            email, roles = intent.target_email.lower(), ("sbam-admin",)
        else:
            body = InvitationCreate.model_validate(row.request_snapshot)
            if row.source_kind != "INVITATION" or body.roles != ["sbam-fde"]:
                raise ExecutionRefusedError()
            email, roles = body.email.lower(), ("sbam-fde",)
        return ProvisioningTarget(
            row.ownership_marker, email, roles, ctx.tenant_id, UUID(tenant.keycloak_org_id)
        )
    except (ValidationError, ValueError):
        raise ExecutionRefusedError() from None


class _ExistingAccount:
    """A promotion has no account to create or enable: the person already signs in. The provider
    steps are no-ops; the role reaches Keycloak through the IdP-sync outbox the routine marks."""

    def __init__(self, subject: str) -> None:
        self.subject = subject

    def prepare(self, target: ProvisioningTarget) -> str:
        return self.subject

    def activate(self, target: ProvisioningTarget, subject: str) -> None:
        return None

    def deliver_setup(self, target: ProvisioningTarget, subject: str) -> None:
        return None


def _promotion_subject(
    session: Session, ctx: TenantContext, row: ProvisioningOperation
) -> str | None:
    """The existing account's Keycloak subject for a PROMOTE operation, else None."""
    if row.source_kind != "APPROVAL":
        return None
    intent = PrivilegedAccountIntent.model_validate(row.request_snapshot)
    if intent.purpose != "PROMOTE" or intent.target_user_id is None:
        return None
    user = UserRepository(session, ctx).get(intent.target_user_id)
    if user is None or str(UUID(user.keycloak_sub)) != user.keycloak_sub:
        raise ExecutionRefusedError()
    return user.keycloak_sub


def _routine_write(
    session: Session,
    mirror: RoutineMirror,
    operation_id: UUID,
    stage: str,
    subject: str,
    owner: UUID,
    fence: int,
    *,
    promote: bool = False,
) -> None:
    """Re-authorize on the server, then make this stage's mirror write (none at ACTIVE)."""
    if not mirror.authorize(session, operation_id, owner, fence):
        raise ExecutionRefusedError()
    if stage == "PENDING":
        action = "VERIFY_PROMOTE" if promote else "CREATE_INVITED"
        mirror.apply(session, operation_id, action, subject, owner, fence)
    elif stage == "PREPARED":
        action = "PROMOTE" if promote else "ACTIVATE"
        mirror.apply(session, operation_id, action, subject, owner, fence)


def _reject_routine(
    session: Session,
    mirror: RoutineMirror,
    row: ProvisioningOperation,
    owner: UUID,
    fence: int,
    now: datetime,
) -> None:
    """Authority is gone (the SERVER said so). A prepared membership is deactivated by the routine,
    which itself refuses unless it sees the revocation; then the operation fails with a fixed code.
    """
    if row.state == "PREPARED" and row.idp_subject:
        mirror.apply(session, row.id, "DEACTIVATE_REFUSED", row.idp_subject, owner, fence)
    row.state = "FAILED"
    row.last_error_code = "AUTHORIZATION_REVOKED"
    row.lease_owner = None
    row.lease_until = None
    _audit(session, row, "PROVISIONING_REFUSED")


def step(
    sessions: SessionFactory,
    ctx: TenantContext,
    operation_id: UUID,
    provider: ProvisioningProvider,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    mirror: RoutineMirror | None = None,
) -> str:
    """Advance at most one stage, retaining durable state on uncertain remote outcomes."""
    owner = uuid4()
    promote = False
    with sessions() as session:
        repo = ProvisioningRepository(session, ctx)
        row = repo.get(operation_id)
        if row is None or row.source_kind not in (
            ("INVITATION", "APPROVAL") if mirror is not None else ("INVITATION",)
        ):
            return "NO_WORK"
        if row.state == "COMPLETE":
            return "COMPLETE"
        if row.state not in NEXT:
            return "NO_WORK"
        try:
            if mirror is None:
                target = _source(session, ctx, row)
                if row.state != "PENDING":
                    if row.idp_subject is None:
                        raise ExecutionRefusedError()
                    _mirror(session, ctx, row, target, row.idp_subject, create=False)
            else:
                target = _routine_target(session, ctx, row)
                existing = _promotion_subject(session, ctx, row)
                if existing is not None:
                    provider = _ExistingAccount(existing)
                    promote = True
        except ExecutionRefusedError:
            return "REFUSED"
        claimed_at = clock()
        row = repo.claim(claimed_at, owner, LEASE, operation_id=operation_id)
        if row is None:
            return "NO_WORK"
        stage, subject, fence = row.state, row.idp_subject, row.lease_fence
        _audit(session, row, "PROVISIONING_CLAIMED")
        if mirror is not None:
            try:
                authorized = mirror.authorize(session, operation_id, owner, fence)
            except LeaseFaultError:
                session.rollback()
                return "LOST_LEASE"
            if not authorized:  # the server sees the source authority gone: no provider call at all
                try:
                    _reject_routine(session, mirror, row, owner, fence, claimed_at)
                except LeaseFaultError:
                    session.rollback()
                    return "LOST_LEASE"
                return "REFUSED" if _commit(session, clock, claimed_at + LEASE) else "LOST_LEASE"
        if not _commit(session, clock, claimed_at + LEASE):
            return "LOST_LEASE"
    # No Session/connection remains checked out across token, provider or SMTP I/O.
    if clock() >= claimed_at + LEASE:
        return "LOST_LEASE"
    error: str | None = None
    try:
        if stage == "PENDING":
            subject = provider.prepare(target)
            if str(UUID(subject)) != subject:
                raise ValueError("invalid provider subject")
        elif stage == "PREPARED" and subject:
            provider.activate(target, subject)
        elif stage == "ACTIVE" and subject:
            provider.deliver_setup(target, subject)
    except ProvisioningConflictError:
        error = "IDP_CONFLICT"
    except (ProvisioningUnavailableError, ValueError):
        error = "DELIVERY_UNAVAILABLE" if stage == "ACTIVE" else "IDP_UNAVAILABLE"
    with sessions() as session:
        repo = ProvisioningRepository(session, ctx)
        row = _lease_under_tenant(
            session,
            ctx,
            repo,
            operation_id,
            owner=owner,
            fence=fence,
            clock=clock,
            advisory=mirror is not None,
        )
        if row is None:
            return "LOST_LEASE"
        try:
            if mirror is None and _source(session, ctx, row) != target:
                raise ExecutionRefusedError()
            if error is None and subject:
                if mirror is None:
                    user = _mirror(session, ctx, row, target, subject, create=stage == "PENDING")
                    if stage == "PREPARED":
                        user.status = "ACTIVE"
                else:
                    _routine_write(
                        session, mirror, operation_id, stage, subject, owner, fence, promote=promote
                    )
                session.flush()
                if not repo.checkpoint(
                    operation_id,
                    owner=owner,
                    fence=fence,
                    now=clock(),
                    state=NEXT[stage],
                    subject=subject,
                ):
                    return "LOST_LEASE"
                _audit(session, row, "PROVISIONING_" + row.state)
                if not _commit(session, clock, claimed_at + LEASE):
                    return "LOST_LEASE"
                return row.state
        except LeaseFaultError:
            session.rollback()
            return "LOST_LEASE"
        except ExecutionRefusedError:
            row = _lease_under_tenant(
                session,
                ctx,
                repo,
                operation_id,
                owner=owner,
                fence=fence,
                clock=clock,
                advisory=mirror is not None,
            )
            if row is None:
                return "LOST_LEASE"
            if mirror is None:
                _reject(session, ctx, row, target, clock())
            else:
                try:
                    _reject_routine(session, mirror, row, owner, fence, clock())
                except LeaseFaultError:
                    session.rollback()
                    return "LOST_LEASE"
            return "REFUSED" if _commit(session, clock, claimed_at + LEASE) else "LOST_LEASE"
        except IntegrityError:
            session.rollback()
            # A foreign local mirror/unique subject race must not grant membership.
            error = "IDP_CONFLICT"
        if error is None:
            error = "IDP_UNAVAILABLE"
        row = _lease_under_tenant(
            session,
            ctx,
            repo,
            operation_id,
            owner=owner,
            fence=fence,
            clock=clock,
            advisory=mirror is not None,
        )
        if row is None:
            return "LOST_LEASE"
        if not repo.retry(
            operation_id,
            owner=owner,
            fence=fence,
            now=clock(),
            delay=timedelta(seconds=min(3600, 5 * 2 ** min(row.attempts, 9))),
            error_code=error,
        ):
            return "LOST_LEASE"
        _audit(
            session, row, "PROVISIONING_FAILED" if row.state == "FAILED" else "PROVISIONING_RETRY"
        )
        if not _commit(session, clock, claimed_at + LEASE):
            return "LOST_LEASE"
        return "FAILED" if row.state == "FAILED" else "RETRY"
