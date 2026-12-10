"""Tenant lifecycle for the platform operator (audit R5, #1270): create, list, suspend, reactivate.

Deliberately NOT an HTTP API. Tenant administration is a platform power; ADR 0049 keeps it off
the customer-facing API until the internal-only operator client (#1279) exists, so it runs as an
audited operator tool (`python -m sbam_api.identity.tenant_cli`). Every change writes an audit row
naming the operator, and none is silent: a suspension ends the tenant's Keycloak sessions through
the same relay a user deactivation uses (every user is queued), and reactivation restores access
without touching each user.

The Keycloak Organization is created FIRST inside the transaction's span: if Keycloak refuses, no
tenant row is committed; if the commit then fails, the organization is removed again.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from sbam_contracts.identity import TenantStatus
from sbam_contracts.invitations import InvitationCreate
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.core.auth import ROLE_ADMIN, CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.core.ids import uuid7
from sbam_api.identity.models import Tenant
from sbam_api.identity.repositories import tenant_admin as repo
from sbam_api.invitations import service as invitations
from sbam_api.invitations.config import InvitationConfig

log = logging.getLogger("sbam_api.tenant_admin")

NAME_MAX = 120
REASON_MAX = 500


class OrgCreator(Protocol):
    def create(self, tenant_id: uuid.UUID, name: str) -> str: ...
    def delete(self, org_id: str) -> None: ...


class TenantAdminError(Exception):
    """A refusal the operator can act on; the message never carries secrets."""


@dataclass(frozen=True)
class TenantRecord:
    id: uuid.UUID
    name: str
    status: str
    keycloak_org_id: str | None
    users: int = 0


def _now() -> datetime:
    return datetime.now(UTC)


def _operator(operator: str) -> str:
    cleaned = operator.strip()
    if not cleaned or len(cleaned) > 100 or any(c in cleaned for c in "\r\n\t\0"):
        raise TenantAdminError("an operator name (1-100 printable characters) is required")
    return f"operator:{cleaned}"


def _as_record(row: Tenant, users: int = 0) -> TenantRecord:
    return TenantRecord(row.id, row.name, row.status, row.keycloak_org_id, users)


def create_tenant(session: Session, orgs: OrgCreator, *, name: str, operator: str) -> TenantRecord:
    actor = _operator(operator)
    clean = " ".join(name.split())
    if not clean or len(clean) > NAME_MAX:
        raise TenantAdminError(f"the tenant name must be 1-{NAME_MAX} characters")
    if repo.tenant_by_name(session, clean) is not None:
        raise TenantAdminError("a tenant with that name already exists")
    tenant = Tenant(id=uuid7(), name=clean, status=TenantStatus.ACTIVE.value, created_by=actor)
    session.add(tenant)
    session.flush()
    try:
        tenant.keycloak_org_id = orgs.create(tenant.id, clean)
    except ApiError:
        session.rollback()
        raise TenantAdminError("the identity provider refused to create the organization") from None
    record(
        session,
        tenant_id=tenant.id,
        actor_id=actor,
        action="TENANT_CREATED",
        entity_type="tenant",
        entity_id=str(tenant.id),
        correlation_id=f"tenant-create:{tenant.id}",
        after={"name": clean, "status": tenant.status, "keycloak_org_id": tenant.keycloak_org_id},
        idempotency_key=f"tenant-created:{tenant.id}",
    )
    try:
        session.commit()
    except Exception:
        session.rollback()
        if tenant.keycloak_org_id:
            orgs.delete(tenant.keycloak_org_id)
        raise
    return _as_record(tenant)


def list_tenants(session: Session) -> list[TenantRecord]:
    counts = repo.user_counts(session)
    return [_as_record(t, counts.get(t.id, 0)) for t in repo.all_tenants(session)]


def set_status(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    status: TenantStatus,
    operator: str,
    reason: str,
) -> TenantRecord:
    actor = _operator(operator)
    why = " ".join(reason.split())
    if not why or len(why) > REASON_MAX:
        raise TenantAdminError(f"a reason (1-{REASON_MAX} characters) is required")
    tenant = repo.lock_tenant_row(session, tenant_id)
    if tenant is None:
        raise TenantAdminError("no such tenant")
    if tenant.status == status.value:
        return _as_record(tenant)  # already there: no second audit row, nothing to converge
    before = tenant.status
    tenant.status = status.value
    queued = repo.mark_users_for_sync(session, tenant.id, _now())
    record(
        session,
        tenant_id=tenant.id,
        actor_id=actor,
        action="TENANT_SUSPENDED" if status is TenantStatus.SUSPENDED else "TENANT_REACTIVATED",
        entity_type="tenant",
        entity_id=str(tenant.id),
        correlation_id=f"tenant-status:{tenant.id}:{uuid7()}",
        before={"status": before},
        after={"status": status.value, "reason": why, "users_queued": queued},
    )
    session.commit()
    return _as_record(tenant)


def invite_first_admin(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    email: str,
    operator: str,
    config: InvitationConfig,
) -> uuid.UUID:
    """Send the tenant's first administrator an invitation (the normal BAM invitation flow)."""
    actor = _operator(operator)
    if session.get(Tenant, tenant_id) is None:
        raise TenantAdminError("no such tenant")
    acting = CurrentUser(
        user_id=uuid.uuid5(uuid.NAMESPACE_URL, actor),
        keycloak_sub=actor,
        tenant_id=tenant_id,
        roles=frozenset({ROLE_ADMIN}),
        display_name=actor,
    )
    row = invitations.create(
        session, acting, InvitationCreate(email=email, roles=["sbam-admin"]), config
    )
    return row.id
