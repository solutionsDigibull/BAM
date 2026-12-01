"""Queries on `email_outbox` for the dispatcher (ADR 0048, E-SMTP.5).

Platform wide on purpose, like `identity.repository.pending_idp_sync`: the relay serves every
tenant and a row carries its own `tenant_id`. The API's enqueue path is elsewhere and tenant-scoped.
"""

import uuid
from datetime import datetime

from sbam_contracts.email_outbox import OutboxState
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from sbam_api.email.models import EmailOutbox


def claim_due(session: Session, now: datetime, limit: int) -> list[EmailOutbox]:
    """Rows to send now, locked with `FOR UPDATE SKIP LOCKED` so two dispatchers never take one.

    Due means PENDING, or FAILED once its `next_attempt_at` has passed, or SENDING whose lease
    (`next_attempt_at`) has expired because the dispatcher that claimed it died. Oldest first.
    """
    waiting = and_(
        EmailOutbox.state.in_((OutboxState.PENDING.value, OutboxState.FAILED.value)),
        or_(EmailOutbox.next_attempt_at.is_(None), EmailOutbox.next_attempt_at <= now),
    )
    lease_expired = and_(
        EmailOutbox.state == OutboxState.SENDING.value, EmailOutbox.next_attempt_at <= now
    )
    return list(
        session.scalars(
            select(EmailOutbox)
            .where(EmailOutbox.deleted_at.is_(None), or_(waiting, lease_expired))
            .order_by(EmailOutbox.next_attempt_at.asc().nulls_first(), EmailOutbox.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    )


def get_for_update(session: Session, outbox_id: uuid.UUID) -> EmailOutbox | None:
    """One row, locked until the transaction ends, so finalizing it cannot race another run."""
    return session.scalars(
        select(EmailOutbox).where(EmailOutbox.id == outbox_id).with_for_update()
    ).one_or_none()
