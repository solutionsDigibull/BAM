"""Queries on `audit_log` and `notification_outbox`. Audit rows are only ever inserted or read."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from sbam_api.audit.models import AuditLog, NotificationOutbox


def record(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    actor_id: str,
    action: str,
    entity_type: str,
    entity_id: str | None,
    correlation_id: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
) -> AuditLog:
    if not correlation_id:
        raise ValueError("audit rows need a correlation_id")
    row = AuditLog(
        tenant_id=tenant_id,
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before=before,
        after=after,
        correlation_id=correlation_id,
        idempotency_key=idempotency_key,
    )
    session.add(row)
    session.flush()
    return row


def find_by_key(
    session: Session, tenant_id: uuid.UUID | None, entity_type: str, entity_id: str, key: str
) -> AuditLog | None:
    """The row an earlier attempt wrote. `tenant_id=None` finds a platform (NULL-tenant) row."""
    query = select(AuditLog).where(
        AuditLog.tenant_id.is_(None) if tenant_id is None else AuditLog.tenant_id == tenant_id,
        AuditLog.entity_type == entity_type,
        AuditLog.entity_id == entity_id,
        AuditLog.idempotency_key == key,
    )
    return session.scalars(query).one_or_none()


def entity_history(
    session: Session, tenant_id: uuid.UUID, entity_type: str, entity_id: str
) -> list[AuditLog]:
    """An entity's audit trail, oldest first (tenant-scoped)."""
    query = (
        select(AuditLog)
        .where(
            AuditLog.tenant_id == tenant_id,
            AuditLog.entity_type == entity_type,
            AuditLog.entity_id == entity_id,
        )
        .order_by(AuditLog.id)
    )
    return list(session.scalars(query))


def search(
    session: Session,
    tenant_id: uuid.UUID,
    *,
    entity_type: str | None = None,
    entity_id: str | None = None,
    actor_id: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    before_id: uuid.UUID | None = None,
    limit: int,
) -> list[AuditLog]:
    """The tenant's rows, newest first (uuid7 ids sort by time), for `GET /admin/audit` (E2.8).

    The tenant is required: platform rows (tenant_id NULL) and other tenants' rows never match.
    `limit + 1` rows tell the caller whether another page exists.
    """
    query = select(AuditLog).where(AuditLog.tenant_id == tenant_id)
    for column, value in (
        (AuditLog.entity_type, entity_type),
        (AuditLog.entity_id, entity_id),
        (AuditLog.actor_id, actor_id),
    ):
        if value is not None:
            query = query.where(column == value)
    if start is not None:
        query = query.where(AuditLog.at >= start)
    if end is not None:
        query = query.where(AuditLog.at <= end)
    if before_id is not None:
        query = query.where(AuditLog.id < before_id)
    return list(session.scalars(query.order_by(AuditLog.id.desc()).limit(limit + 1)))


def enqueue(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    audit_id: uuid.UUID,
    type: str,
    payload: dict[str, Any],
) -> NotificationOutbox:
    row = NotificationOutbox(tenant_id=tenant_id, audit_id=audit_id, type=type, payload=payload)
    session.add(row)
    session.flush()
    return row


def claim_pending_outbox(
    session: Session, limit: int, now: datetime, stale: timedelta
) -> list[NotificationOutbox]:
    """Claim undispatched rows for this pass: due means never claimed, or claimed past `stale` (the
    claimer died before finalizing). `FOR UPDATE SKIP LOCKED` so two concurrent dispatchers never
    take the same row; `claimed_at` makes the claim durable across the commit that releases that
    lock, so a crash between here and dispatch is recovered by the next stale pass, not resent by a
    second one running right now (external_effect_saga). Caller commits before using the rows."""
    query = (
        select(NotificationOutbox)
        .where(
            NotificationOutbox.dispatched_at.is_(None),
            or_(
                NotificationOutbox.claimed_at.is_(None),
                NotificationOutbox.claimed_at < now - stale,
            ),
        )
        .order_by(NotificationOutbox.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    rows = list(session.scalars(query))
    for row in rows:
        row.claimed_at = now
        row.attempts += 1
    return rows


def get_outbox_for_update(session: Session, outbox_id: uuid.UUID) -> NotificationOutbox | None:
    """One row, locked until the transaction ends, so finalizing it cannot race another claimer."""
    return session.scalars(
        select(NotificationOutbox).where(NotificationOutbox.id == outbox_id).with_for_update()
    ).one_or_none()


def previous_transition_at(session: Session, audit: AuditLog) -> datetime | None:
    """When the same entity last changed before `audit`: the time it spent in that stage (E16.2)."""
    query = (
        select(AuditLog.at)
        .where(
            AuditLog.tenant_id == audit.tenant_id,
            AuditLog.entity_type == audit.entity_type,
            AuditLog.entity_id == audit.entity_id,
            AuditLog.at < audit.at,
        )
        .order_by(AuditLog.at.desc())
        .limit(1)
    )
    return session.scalar(query)


def known_entity_ids(session: Session, entity_type: str, ids: list[str]) -> set[str]:
    """System job only: which of these entity ids already have an audit row of this type (any
    tenant). Lets an import that reads the same source twice write each item once."""
    if not ids:
        return set()
    query = select(AuditLog.entity_id).where(
        AuditLog.entity_type == entity_type, AuditLog.entity_id.in_(ids)
    )
    return {i for i in session.scalars(query) if i}


def last_written(session: Session, entity_types: list[str]) -> datetime | None:
    """System job only: when the newest audit row of these types was written."""
    found = session.scalar(
        select(func.max(AuditLog.at)).where(AuditLog.entity_type.in_(entity_types))
    )
    return found if found is None or found.tzinfo else found.replace(tzinfo=UTC)
