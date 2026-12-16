"""Notification outbox dispatch (TD §14.7, §17; external_effect_saga, migration 0121).

Transitions write an outbox row in their own transaction; `dispatch_pending` runs only after the
commit, so a rolled-back transition never notifies.

A pass claims its rows first (`claimed_at` + `attempts` durably committed), THEN calls the sink for
each one outside any lock, THEN finalizes each row in its own short transaction. A *handled* sink
failure releases the claim right away (`claimed_at = NULL`, last_error = exception type), so the
very next pass may retry it - the failure is known, there is no ambiguity to wait out. A process
that dies anywhere in this sequence (never reaches finalize) leaves the claim held, and only the
next pass's staleness check (`CLAIM_STALE`) recovers it, since that dispatcher's outcome is
genuinely unknown. Neither path double-counts: finalize only takes effect if this call still holds
the claim it started with (`row.attempts == item.attempt`, the same optimistic check as
`email_outbox`'s `attempt_count` - an int, not the claim timestamp, so it round-trips the same way
on SQLite as on Postgres), so a row a later pass already re-claimed and finished is left alone.

The sink is a port: the in-app `notifications` table and its API (TD §8.13, §17) plug in later.
Each pass also hands its rows to analytics (E16.2), fire-and-forget: PostHog never holds it up.
"""

import logging
import operator
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Protocol
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from sbam_api.audit.repository import claim_pending_outbox, get_outbox_for_update
from sbam_api.db.base import utcnow
from sbam_api.db.platform_jobs import job_session, run_per_tenant

if TYPE_CHECKING:
    from sbam_api.analytics import Analytics

log = logging.getLogger("sbam_api.notifications")

CLAIM_STALE = timedelta(minutes=5)  # a claim older than this belongs to a dead dispatcher


@dataclass(frozen=True)
class OutboxItem:
    id: UUID
    tenant_id: UUID
    type: str
    payload: dict[str, Any]
    # The claim this dispatch must still hold to finalize: the row's `attempts` right after this
    # pass's claim incremented it (only `dispatch_pending` sets this for real; 0 keeps direct
    # `OutboxItem(...)` construction - sinks tested on their own, without a claim at all -
    # source-compatible).
    attempt: int = 0


class NotificationSink(Protocol):
    def send(self, item: OutboxItem) -> None: ...


class LogSink:
    """Default until the notifications module lands: one log line per notification."""

    def send(self, item: OutboxItem) -> None:
        log.info("notification %s for tenant %s", item.type, item.tenant_id)


def dispatch_pending(
    sessions: sessionmaker[Session],
    sink: NotificationSink,
    limit: int = 100,
    analytics: "Analytics | None" = None,
) -> int:
    """Send pending notifications; returns how many were sent."""
    from sbam_api.analytics import default_analytics

    def work(tenant_id: uuid.UUID | None, session: Session) -> int:
        rows = claim_pending_outbox(session, limit, utcnow(), CLAIM_STALE)
        (analytics or default_analytics()).send(session, rows)  # never raises
        items = [OutboxItem(r.id, r.tenant_id, r.type, r.payload, r.attempts) for r in rows]
        session.commit()  # claim is durable before any external effect is attempted
        return sum(_dispatch_one(sessions, sink, tenant_id, item) for item in items)

    # One restricted JOB session per bound tenant (no cross-tenant identity); `limit` is per tenant.
    return run_per_tenant(sessions, "notification outbox dispatch", work, operator.add, 0)


def _dispatch_one(
    sessions: sessionmaker[Session],
    sink: NotificationSink,
    tenant_id: uuid.UUID | None,
    item: OutboxItem,
) -> int:
    error: str | None = None
    try:
        sink.send(item)
    except Exception as exc:  # retried once the claim goes stale
        error = type(exc).__name__
        log.warning(
            "notification outbox dispatch failed: %s", error, extra={"outbox_id": str(item.id)}
        )
    with job_session(sessions, "notification outbox dispatch finalize", tenant_id) as session:
        row = get_outbox_for_update(session, item.id)
        if row is None or row.dispatched_at is not None or row.attempts != item.attempt:
            return 0  # finalized or re-claimed by someone else already; this attempt does nothing
        if error is not None:
            row.last_error = error
            row.claimed_at = None  # a handled failure is known, not ambiguous: free to retry now
            session.commit()
            return 0
        row.dispatched_at = utcnow()
        session.commit()
        return 1
