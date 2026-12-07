"""Outbox retention (audit R19, ADR 0048): a finished message does not keep its recipient.

A SENT or DEAD row older than `retention_days` has its recipient address masked, its subject and
context cleared, and is soft-deleted. The row itself (with its idempotency key) stays, so a retried
logical message is still never sent twice, and the update-only change needs no DELETE privilege.
Idempotent: a second pass finds nothing. `now` comes from the caller (the workflow clock).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sbam_contracts.email_outbox import OutboxState
from sqlalchemy import select
from sqlalchemy.orm import Session

from sbam_api.email.dispatch import mask_address
from sbam_api.email.models import EmailOutbox

_FINISHED = (OutboxState.SENT.value, OutboxState.DEAD.value)
_BATCH = 500


def scrub_finished(session: Session, now: datetime, retention_days: int) -> int:
    """Scrub finished rows older than the window; returns how many. Commits."""
    if retention_days < 1:
        raise ValueError("retention_days must be at least 1")
    cutoff = now - timedelta(days=retention_days)
    total = 0
    while True:
        rows = session.scalars(
            select(EmailOutbox)
            .where(
                EmailOutbox.state.in_(_FINISHED),
                EmailOutbox.deleted_at.is_(None),
                EmailOutbox.updated_at < cutoff,
            )
            .order_by(EmailOutbox.updated_at)
            .limit(_BATCH)
            .with_for_update(skip_locked=True)
        ).all()
        if not rows:
            break
        for row in rows:
            row.to_email = mask_address(row.to_email)
            row.subject = "[removed after retention]"
            row.context = None
            row.rendered_body = None
            row.deleted_at = now
        session.flush()
        total += len(rows)
    session.commit()
    return total
