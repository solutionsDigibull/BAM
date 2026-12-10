"""Outbox retention on the legacy (un-routed) path (audit R19, ADR 0048).

Hard-deletes a delivered (SENT) row older than `delivered_days` and a terminally failed (DEAD) row
older than `failed_days`. Never a held row (`legal_hold`), never PENDING, SENDING or FAILED (still
being delivered or retried). One count-only audit row per tenant and state records what was removed
(no address, no content), so the evidence outlives the rows. Idempotent. The routed path does the
same through `bam_platform.purge_email_outbox_v1` (`db/platform_housekeeping_sql.py`).
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from sbam_contracts.email_outbox import OutboxState
from sqlalchemy import and_, delete, or_
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.email.models import EmailOutbox

SYSTEM_ACTOR = "system"


def purge_finished(session: Session, now: datetime, delivered_days: int, failed_days: int) -> int:
    """Delete the rows past retention; returns how many. Commits."""
    if delivered_days < 1 or failed_days < 1:
        raise ValueError("retention periods must be at least 1 day")
    delivered_cutoff = now - timedelta(days=delivered_days)
    failed_cutoff = now - timedelta(days=failed_days)
    removed = session.execute(
        delete(EmailOutbox)
        .where(
            EmailOutbox.legal_hold.is_(False),
            or_(
                and_(
                    EmailOutbox.state == OutboxState.SENT.value,
                    EmailOutbox.sent_at < delivered_cutoff,
                ),
                and_(
                    EmailOutbox.state == OutboxState.DEAD.value,
                    EmailOutbox.updated_at < failed_cutoff,
                ),
            ),
        )
        .returning(EmailOutbox.tenant_id, EmailOutbox.state)
        .execution_options(synchronize_session=False)
    ).all()
    counts = Counter((tenant_id, state) for tenant_id, state in removed)
    for (tenant_id, state), purged in sorted(
        counts.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])
    ):
        record(
            session,
            tenant_id=tenant_id,
            actor_id=SYSTEM_ACTOR,
            action="EMAIL_OUTBOX_PURGED",
            entity_type="email_outbox",
            entity_id=f"{tenant_id}:{state}:{now.isoformat()}",
            correlation_id="platform-housekeeping",
            after={
                "state": state,
                "purged": purged,
                "delivered_days": delivered_days,
                "failed_days": failed_days,
            },
        )
    session.commit()
    return len(removed)
