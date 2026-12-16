# ruff: noqa: E501
"""The target's OWN invitation for a privileged CREATE approval (ADR 0050 decision 2, approval-executor contract).

It proves the TARGET's mailbox and nothing else: `membership=false`, roles exactly `['sbam-admin']`, created by the
initiating admin, with an id that is a pure function of the approval id (so the routines can find it without any
argument and no second one can exist). Accepting it grants nothing: the `sbam-admin` role is written solely by the APPROVAL
branch of the provisioning routines, under the operation, behind their every-call authority re-checks. The FDE discovery
ignores it (it only takes `['sbam-fde']`), so accepting this link can never self-provision an administrator.
"""

import hashlib
import uuid
from datetime import timedelta

from sbam_contracts.email_outbox import EmailKind, EmailMessage
from sbam_contracts.invitations import InvitationState
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sbam_api.core.clock import aware
from sbam_api.db.base import utcnow
from sbam_api.db.repository import TenantContext
from sbam_api.identity.models import Tenant, User
from sbam_api.invitations import tokens
from sbam_api.invitations.config import InvitationConfig
from sbam_api.invitations.models import Invitation
from sbam_api.invitations.outbox import enqueue
from sbam_api.invitations.repository import EmailOutboxRepository, InvitationRepository

ADMIN_ROLES = ["sbam-admin"]
SUBJECT = "You have been invited to SBAM"


def invitation_id_for(approval_id: uuid.UUID) -> uuid.UUID:
    """md5-derived so the SQL routines compute the very same value: `md5('approval-invitation:' || id)::uuid`."""
    digest = hashlib.md5(f"approval-invitation:{approval_id}".encode(), usedforsecurity=False)
    return uuid.UUID(digest.hexdigest())


def create_target_invitation(
    session: Session,
    ctx: TenantContext,
    *,
    approval_id: uuid.UUID,
    initiator_id: uuid.UUID,
    initiator_sub: str,
    target_email: str,
    config: InvitationConfig,
) -> bool:
    """Insert the invitation and queue its email, flushed, NOT committed (the confirm transaction owns it).
    False when it already exists (a replay of the same approval): nothing is queued twice."""
    existing = session.get(Invitation, invitation_id_for(approval_id))
    if existing is not None:
        return False
    token = tokens.new_token()
    now = utcnow()
    row = Invitation(
        id=invitation_id_for(approval_id),
        tenant_id=ctx.tenant_id,
        email=target_email.lower(),
        roles=list(ADMIN_ROLES),
        membership=False,
        state=InvitationState.PENDING.value,
        token_hash=tokens.hash_token(token),
        expires_at=now + timedelta(seconds=config.ttl_seconds),
        last_sent_at=now,
        resend_count=0,
        created_by=initiator_sub,
    )
    try:
        with session.begin_nested():
            InvitationRepository(session, ctx).add(row)
    except IntegrityError:
        return False  # a PENDING invitation for this address already exists in the tenant: not ours to send
    tenant = session.get(Tenant, ctx.tenant_id)
    inviter = session.get(User, initiator_id)
    enqueue(
        EmailOutboxRepository(session, ctx),
        EmailMessage(
            kind=EmailKind.INVITATION,
            to=row.email,
            subject=SUBJECT,
            template="invitation",
            context={
                "tenant_name": tenant.name if tenant else "SBAM",
                "inviter_name": (
                    (inviter.display_name or inviter.email) if inviter else "An administrator"
                ),
                "accept_url": f"{config.accept_url_base}?token={token}",
                "expires_at": aware(row.expires_at).strftime("%Y-%m-%d %H:%M UTC"),
                "roles": list(ADMIN_ROLES),
            },
            idempotency_key=f"invitation:{row.id}:send:0",
        ),
        created_by=initiator_sub,
    )
    return True
