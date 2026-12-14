"""Erase one person's membership of one tenant (audit R8): the operator's right-to-erasure tool.

What it does, in this order:
1. refuses unless the membership is DEACTIVATED (deactivation already ended their access and
   sessions; erasure is a separate, deliberate second step);
2. deletes the Keycloak account when this was the account's LAST live membership (an account that
   still belongs to another tenant is kept: it is one global identity, and that tenant's data is
   not this tenant's to remove). A failure here stops everything; nothing is half-erased;
3. scrubs the mirror row (address, name, subject, roles), removes project assignments, scrubs this
   tenant's invitations and queued mail to the address, and writes one audit row without any
   personal data.

What it cannot do, by design: `audit_log` is append-only, and earlier rows (`USER_INVITED`,
`USER_EMAIL_CHANGED`) hold the address. Those rows are NOT edited (tamper evidence is the point of
the log). Whether to encrypt those fields per person so erasure can destroy the key is an open
design decision recorded in docs/security/audit-2026-12-07-traceability.md.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from sbam_contracts.identity import UserStatus
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.identity.repositories import erasure as repo
from sbam_api.identity.tenant_admin import REASON_MAX, TenantAdminError, _operator

ERASED_DOMAIN = "erased.invalid"


class AccountDeleter(Protocol):
    def delete_account(self, keycloak_sub: str) -> bool: ...


@dataclass(frozen=True)
class ErasureResult:
    user_id: uuid.UUID
    account_deleted: bool
    invitations_scrubbed: int
    mail_scrubbed: int
    assignments_removed: int


def erase_user(
    session: Session,
    accounts: AccountDeleter,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    operator: str,
    reason: str,
) -> ErasureResult:
    actor = _operator(operator)
    why = " ".join(reason.split())
    if not why or len(why) > REASON_MAX:
        raise TenantAdminError(f"a reason (1-{REASON_MAX} characters) is required")
    user = repo.lock_user(session, tenant_id, user_id)
    if user is None:
        raise TenantAdminError("no such user in that tenant")
    if user.deleted_at is not None and user.keycloak_sub.startswith("erased:"):
        raise TenantAdminError("this membership is already erased")
    if user.status != UserStatus.DEACTIVATED.value:
        raise TenantAdminError("deactivate the user first; erasure only follows a deactivation")

    old_email, sub = user.email, user.keycloak_sub
    keep_account = repo.other_live_memberships(session, sub, tenant_id) > 0
    deleted = False
    if not keep_account:
        deleted = accounts.delete_account(sub)  # raises on failure: nothing below has happened

    now = datetime.now(UTC)
    placeholder = f"erased+{user.id}@{ERASED_DOMAIN}"
    assignments = repo.remove_project_assignments(session, tenant_id, user.id)
    invitations = mails = 0
    if old_email:
        invitations = repo.scrub_invitations(session, tenant_id, old_email, placeholder, now)
        mails = repo.scrub_outbox(session, tenant_id, old_email, placeholder, now)
    user.email = placeholder
    user.display_name = "Erased user"
    user.keycloak_sub = f"erased:{user.id}"
    user.portal_roles = []
    user.last_session_id = None
    user.idp_sync_pending_at = None
    user.idp_synced_roles = None
    user.sessions_valid_after = now
    user.status = UserStatus.DEACTIVATED.value
    user.deleted_at = now
    record(
        session,
        tenant_id=tenant_id,
        actor_id=actor,
        action="USER_ERASED",
        entity_type="user",
        entity_id=str(user.id),
        correlation_id=f"user-erase:{user.id}",
        after={
            "reason": why,
            "account_deleted": deleted,
            "account_kept_other_tenants": keep_account,
            "invitations_scrubbed": invitations,
            "mail_scrubbed": mails,
            "assignments_removed": assignments,
        },
        idempotency_key=f"user-erased:{user.id}",
    )
    session.commit()
    return ErasureResult(user.id, deleted, invitations, mails, assignments)
