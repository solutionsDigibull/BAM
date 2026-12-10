"""Platform-level tenant queries for the operator tool: whole-table, never on a request."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from sbam_api.identity.models import Tenant, User


def all_tenants(session: Session) -> list[Tenant]:
    return list(session.scalars(select(Tenant).order_by(func.lower(Tenant.name), Tenant.id)))


def tenant_by_name(session: Session, name: str) -> Tenant | None:
    return session.scalar(select(Tenant).where(func.lower(Tenant.name) == name.lower()))


def lock_tenant_row(session: Session, tenant_id: uuid.UUID) -> Tenant | None:
    return session.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())


def user_counts(session: Session) -> dict[uuid.UUID, int]:
    rows = session.execute(
        select(User.tenant_id, func.count())
        .where(User.deleted_at.is_(None))
        .group_by(User.tenant_id)
    )
    return {tenant_id: count for tenant_id, count in rows}


def mark_users_for_sync(session: Session, tenant_id: uuid.UUID, at: datetime) -> int:
    """Queue every user of the tenant for the identity-provider relay (sessions end on suspend)."""
    result = session.execute(
        update(User)
        .where(User.tenant_id == tenant_id, User.deleted_at.is_(None))
        .values(idp_sync_pending_at=at)
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
