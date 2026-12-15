"""Invitation service (ADR 0048, E-SMTP.3): create, resend, accept, expire, revoke.

The raw token exists only in the email link (queued into `email_outbox`, nulled once sent) and in
the accept request; the row keeps its SHA-256 hash. Accept is one atomic UPDATE: single-use, and an
unknown, expired, consumed, revoked or wrong-tenant token all answer the same 404.

Accept activates the tenant membership: an INVITED row of the users mirror for that address in the
invitation's tenant becomes ACTIVE. Accept is database-only: the invite creates the Keycloak account
(unverified) and sends the `VERIFY_EMAIL` / `UPDATE_PASSWORD` actions, and Keycloak itself owns
`emailVerified`. The operation-owned provisioning flow sets it at activation.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sbam_contracts.api import ErrorCode
from sbam_contracts.email_outbox import EmailKind, EmailMessage
from sbam_contracts.invitations import InvitationAccept, InvitationCreate, InvitationState
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.core.auth import ROLE_ADMIN, ROLE_FDE, CurrentUser
from sbam_api.core.clock import aware
from sbam_api.core.conventions import ApiError, check_if_match, guard_privileged_grant, not_found
from sbam_api.core.logging import correlation_id_var
from sbam_api.email_policy import service as email_policy
from sbam_api.identity import repository as identity_repository
from sbam_api.identity.keycloak_admin import user_exists
from sbam_api.identity.models import Tenant, User
from sbam_api.invitations import repository, tokens
from sbam_api.invitations.config import DAY_SECONDS, InvitationConfig
from sbam_api.invitations.models import Invitation
from sbam_api.invitations.outbox import enqueue
from sbam_api.invitations.repository import EmailOutboxRepository, InvitationRepository

ENTITY = "invitation"
SUBJECT = "You have been invited to SBAM"
TEMPLATE = "invitation"
PENDING_DETAIL = "An invitation for this address is already pending."


def _now() -> datetime:
    return datetime.now(UTC)


def _audit(
    session: Session,
    tenant_id: uuid.UUID,
    actor: str,
    action: str,
    invitation_id: uuid.UUID,
    after: dict[str, Any],
) -> None:
    """Never carries the token or its hash."""
    record(
        session,
        tenant_id=tenant_id,
        actor_id=actor,
        action=action,
        entity_type=ENTITY,
        entity_id=str(invitation_id),
        before=None,
        after=after,
        correlation_id=correlation_id_var.get() or "unknown",
    )


def _rate_limited(seconds: float, what: str) -> ApiError:
    wait = str(max(1, int(seconds + 0.999)))
    return ApiError(
        429,
        ErrorCode.RATE_LIMITED,
        "Too many requests",
        f"{what} Try again in {wait} s.",
        headers={"Retry-After": wait},
    )


def _conflict(detail: str) -> ApiError:
    return ApiError(409, ErrorCode.CONFLICT, "Conflict", detail)


def _queue_email(
    session: Session,
    actor: CurrentUser,
    tenant: Tenant,
    row: Invitation,
    token: str,
    config: InvitationConfig,
    key: str,
) -> None:
    base = config.membership_accept_url_base if row.membership else config.accept_url_base
    inviter = session.get(User, actor.user_id)
    inviter_name = (inviter.display_name or inviter.email) if inviter else None
    enqueue(
        EmailOutboxRepository(session, actor.context()),
        EmailMessage(
            kind=EmailKind.INVITATION,
            to=row.email,
            subject=SUBJECT,
            template=TEMPLATE,
            context={
                "tenant_name": tenant.name,
                "inviter_name": inviter_name or "An administrator",
                "accept_url": f"{base}?token={token}",
                "expires_at": aware(row.expires_at).strftime("%Y-%m-%d %H:%M UTC"),
                "roles": list(row.roles),
            },
            idempotency_key=key,
        ),
        created_by=actor.keycloak_sub,
    )


def _expire_row(session: Session, row: Invitation, now: datetime) -> None:
    expired = repository.expire_where(session, Invitation.id == row.id, now=now)
    for hit in expired:
        _audit(
            session,
            hit["tenant_id"],
            "system",
            "INVITATION_EXPIRED",
            hit["id"],
            {"state": "EXPIRED"},
        )
    session.refresh(row)


# --- admin side ---------------------------------------------------------------------------------


def create(
    session: Session,
    actor: CurrentUser,
    body: InvitationCreate,
    config: InvitationConfig,
    *,
    membership: bool = False,
    require_admin_approval: bool = False,
) -> Invitation:
    row = apply_create(
        session,
        actor,
        body,
        config,
        membership=membership,
        require_admin_approval=require_admin_approval,
    )
    session.commit()
    return row


def apply_create(
    session: Session,
    actor: CurrentUser,
    body: InvitationCreate,
    config: InvitationConfig,
    *,
    membership: bool = False,
    require_admin_approval: bool = False,
    policy_check: Callable[[Session, str], None] | None = None,
) -> Invitation:
    """Invitation + queued email + audit, flushed, NO commit (the caller's transaction owns it).

    `policy_check` is the tenant email-domain policy check: the direct path's by default; the joined
    command passes the routed routine's. It raises 422 and nothing is created."""
    guard_privileged_grant(map(str, body.roles), enabled=require_admin_approval)  # SF-13
    tenant = session.get(Tenant, actor.tenant_id)
    if tenant is None:
        raise not_found()
    email = body.email.lower()
    repo = InvitationRepository(session, actor.context())
    now = _now()
    if identity_repository.email_in_tenant(session, tenant.id, email):
        raise user_exists()
    if policy_check is None:
        email_policy.check_invite(session, actor, email)
    else:
        policy_check(session, email)
    made = repo.created_since(actor.keycloak_sub, now - timedelta(hours=1))
    if made >= config.create_per_hour:
        raise _rate_limited(3600, "Too many invitations created.")
    live = repo.live_for(email)
    if live is not None:
        if aware(live.expires_at) > now:
            raise _conflict(PENDING_DETAIL)
        _expire_row(session, live, now)
    token = tokens.new_token()
    try:
        with session.begin_nested():
            row = repo.add(
                Invitation(
                    email=email,
                    roles=sorted(map(str, body.roles)),
                    membership=membership,
                    state=InvitationState.PENDING.value,
                    token_hash=tokens.hash_token(token),
                    expires_at=now + timedelta(seconds=config.ttl_seconds),
                    last_sent_at=now,
                    resend_count=0,
                    created_by=actor.keycloak_sub,
                )
            )
    except IntegrityError:
        # A concurrent create got in between the check and this insert: the partial unique
        # index (tenant, email WHERE PENDING, #1277) refused the second row. Same answer.
        raise _conflict(PENDING_DETAIL) from None
    _queue_email(session, actor, tenant, row, token, config, f"invitation:{row.id}:send:0")
    _audit(
        session,
        tenant.id,
        str(actor.user_id),
        "INVITATION_SENT",
        row.id,
        {
            "email": email,
            "roles": row.roles,
            "membership": membership,
            "expires_at": row.expires_at.isoformat(),
        },
    )
    return row


def get(session: Session, actor: CurrentUser, invitation_id: uuid.UUID) -> Invitation:
    row = InvitationRepository(session, actor.context()).get(invitation_id)
    if row is None:
        raise not_found()
    return row


def list_all(session: Session, actor: CurrentUser) -> list[Invitation]:
    return InvitationRepository(session, actor.context()).all_rows()


def resend(
    session: Session,
    actor: CurrentUser,
    invitation_id: uuid.UUID,
    if_match: str | None,
    config: InvitationConfig,
) -> Invitation:
    """A fresh token (the old link stops working) and a fresh expiry, within the cooldown and the
    daily cap."""
    row, expired = apply_resend(session, actor, invitation_id, if_match, config)
    session.commit()
    if expired:
        raise _conflict("This invitation has expired. Create a new one.")
    return row


def apply_resend(
    session: Session,
    actor: CurrentUser,
    invitation_id: uuid.UUID,
    if_match: str | None,
    config: InvitationConfig,
    policy_check: Callable[[Session, str], None] | None = None,
) -> tuple[Invitation, bool]:
    """Resend change, flushed, NO commit. `True` = the invitation had expired: the expiry was
    recorded and the CALLER raises the 409 after committing it.

    `policy_check` is the tenant email-domain policy re-check (direct by default, routed under the
    joined command): a pending invitation whose address the CURRENT policy no longer admits is not
    mailed again (422, no token rotated, no email queued)."""
    repo = InvitationRepository(session, actor.context())
    row = repo.get(invitation_id)
    if row is None:
        raise not_found()
    tenant = session.get(Tenant, actor.tenant_id)
    if tenant is None:
        raise not_found()
    check_if_match(if_match, row.row_version)
    now = _now()
    if row.state != InvitationState.PENDING.value:
        raise _conflict("Only a pending invitation can be resent.")
    if aware(row.expires_at) <= now:
        _expire_row(session, row, now)
        return row, True
    if policy_check is None:
        email_policy.check_invite(session, actor, row.email)
    else:
        policy_check(session, row.email)
    if row.last_sent_at is not None:
        wait = aware(row.last_sent_at) + timedelta(seconds=config.resend_cooldown_seconds) - now
        if wait.total_seconds() > 0:
            raise _rate_limited(wait.total_seconds(), "This invitation was just sent.")
    outbox = EmailOutboxRepository(session, actor.context())
    since = now - timedelta(seconds=DAY_SECONDS)
    if outbox.count_keys_since(f"invitation:{row.id}:resend:", since) >= config.resend_max_per_day:
        raise _rate_limited(DAY_SECONDS, "Resend limit reached for today.")
    token = tokens.new_token()
    row.token_hash = tokens.hash_token(token)
    row.last_sent_at = now
    row.resend_count += 1
    row.expires_at = now + timedelta(seconds=config.ttl_seconds)
    repo.update(row, row.row_version)
    _queue_email(
        session, actor, tenant, row, token, config, f"invitation:{row.id}:resend:{row.resend_count}"
    )
    _audit(
        session,
        tenant.id,
        str(actor.user_id),
        "INVITATION_SENT",
        row.id,
        {"email": row.email, "resend": row.resend_count, "expires_at": row.expires_at.isoformat()},
    )
    return row, False


def revoke(
    session: Session, actor: CurrentUser, invitation_id: uuid.UUID, if_match: str | None
) -> Invitation:
    row = apply_revoke(session, actor, invitation_id, if_match)
    session.commit()
    return row


def apply_revoke(
    session: Session, actor: CurrentUser, invitation_id: uuid.UUID, if_match: str | None
) -> Invitation:
    """Revocation + audit, flushed, NO commit."""
    repo = InvitationRepository(session, actor.context())
    row = repo.get(invitation_id)
    if row is None:
        raise not_found()
    check_if_match(if_match, row.row_version)
    if row.state != InvitationState.PENDING.value:
        raise _conflict("Only a pending invitation can be revoked.")
    row.state = InvitationState.REVOKED.value
    repo.update(row, row.row_version)
    _audit(
        session,
        row.tenant_id,
        str(actor.user_id),
        "INVITATION_REVOKED",
        row.id,
        {"email": row.email},
    )
    return row


# --- the recipient and the sweep ----------------------------------------------------------------


def accept(session: Session, body: InvitationAccept, now: datetime | None = None) -> None:
    """Consume the token. Raises the one 404 unless this call flipped a live PENDING row."""
    now = now or _now()
    token_hash = tokens.hash_token(body.token)
    hit = repository.accept_by_hash(session, token_hash, now)
    if hit is None:
        # The same work as a hit, so timing does not separate "unknown" from "expired"; an expired
        # PENDING row is also flipped to EXPIRED here.
        tokens.matches(body.token, tokens.DUMMY_HASH)
        for gone in repository.expire_where(session, Invitation.token_hash == token_hash, now=now):
            _audit(
                session,
                gone["tenant_id"],
                "system",
                "INVITATION_EXPIRED",
                gone["id"],
                {"state": "EXPIRED"},
            )
        session.commit()
        raise not_found()
    email = hit["email"]
    if not email_policy.activation_allowed(session, hit["tenant_id"], email):
        # the token is not consumed: the invitation stays PENDING (an admin can revoke it)
        session.rollback()
        tokens.matches(body.token, tokens.DUMMY_HASH)  # the same work as any refusal
        raise not_found()
    repository.activate_invited(session, hit["tenant_id"], email, now)
    _audit(
        session,
        hit["tenant_id"],
        f"invitee:{hit['id']}",
        "INVITATION_ACCEPTED",
        hit["id"],
        {"email": email, "roles": list(hit["roles"])},
    )
    session.commit()


PORTAL_MEMBER_ROLES = frozenset({ROLE_ADMIN, ROLE_FDE})


def accept_membership(
    session: Session, account: CurrentUser, token: str, now: datetime | None = None
) -> tuple[Tenant, list[str]]:
    """An EXISTING account accepts an invitation to join one more tenant.

    * The caller is a verified, signed-in account whose VERIFIED email equals the invited address;
      anything else is the same single 404 (and the token is NOT consumed by the wrong person).
    * Single use and expiry are decided by one UPDATE ... WHERE PENDING; a concurrent revoke or
      second accept loses cleanly. The match on the address is part of that same statement.
    * The membership is exactly the roles the invitation names (portal roles only, never
      super-admin) in exactly that tenant, as its own tenant-local user row. Nothing is copied from
      the account's other tenants, and an existing row (even a deactivated one) is never revived.
    """
    now = now or _now()
    email = (account.email or "").lower()
    token_hash = tokens.hash_token(token)
    ok = bool(email) and account.email_verified
    hit = (
        repository.accept_by_hash(session, token_hash, now, membership=True, email=email)
        if ok
        else None
    )
    if hit is None:
        tokens.matches(token, tokens.DUMMY_HASH)  # the same work as a hit: no timing oracle
        session.rollback()
        raise not_found()
    roles = [r for r in hit["roles"] if r in PORTAL_MEMBER_ROLES]
    tenant = session.get(Tenant, hit["tenant_id"])
    already = identity_repository.user_by_sub(session, account.keycloak_sub, hit["tenant_id"])
    if (
        not roles
        or tenant is None
        or tenant.status != "ACTIVE"
        or already is not None
        or not email_policy.activation_allowed(
            session, hit["tenant_id"], email
        )  # re-check at FINAL activation
    ):
        session.rollback()  # the token is not consumed for a membership that cannot be created
        raise not_found()
    membership_id = uuid.uuid5(hit["tenant_id"], account.keycloak_sub)
    created = identity_repository.insert_user_if_new(
        session,
        {
            "id": membership_id,
            "tenant_id": hit["tenant_id"],
            "keycloak_sub": account.keycloak_sub,
            "email": email,
            "display_name": account.display_name,
            "portal_roles": sorted(roles),
            "status": "ACTIVE",
            "last_login_at": now,
            "created_by": f"invitation:{hit['id']}",
            # Keycloak is told about the new roles through the same outbox as every role change
            "idp_sync_pending_at": now,
            "idp_synced_roles": [],
        },
    )
    if not created:
        session.rollback()
        raise not_found()
    _audit(
        session,
        hit["tenant_id"],
        f"member:{account.keycloak_sub}",
        "MEMBERSHIP_ACCEPTED",
        hit["id"],
        {"email": email, "roles": sorted(roles), "user_id": str(membership_id)},
    )
    session.commit()
    return tenant, sorted(roles)


def expire_due(session: Session, now: datetime | None = None) -> int:
    """Sweep: every PENDING invitation past its expiry becomes EXPIRED (audited). Returns how many.
    For a scheduled job; across tenants by design."""
    gone = repository.expire_where(session, now=now or _now())
    for hit in gone:
        _audit(
            session,
            hit["tenant_id"],
            "system",
            "INVITATION_EXPIRED",
            hit["id"],
            {"state": "EXPIRED"},
        )
    session.commit()
    return len(gone)
