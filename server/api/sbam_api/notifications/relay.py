# ruff: noqa: E501
"""PRIVATE relay (C4a): fan a dispatched notification INTENT out to the project's CURRENT members.

Contract bounds (docs/security/phase-c4-private-notification-authority-contract.md), each asserted in tests:
* tenant-fenced: every statement runs on the tenant's own PRIVATE login under the barrier, and keys on `tenant_id`;
* the ONLY cross-user write is a `notifications` row derived from a dispatched intent of this tenant (through
  `notify_project`, which writes nothing else); no other private store is touched;
* recipients are decided NOW: the project's current active members, never those at intent time. The member list is read
  in this transaction's snapshot (PRIVATE holds no UPDATE on `project_members`, so it cannot take FOR SHARE);
* exactly once: one notification per (intent source, recipient) by insert-if-new, and the intent is marked dispatched in the
  SAME transaction, so a crash re-runs the whole set;
* only intents whose `type` is on the member-fan-out allowlist are picked up; any other type is left untouched (not
  errored, not swept); intents are claimed FOR UPDATE SKIP LOCKED so parallel relays do not contend;
* a member-fan-out intent without a valid project id is refused (closed with an error, no notification);
* evidence is ids and counts only."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sbam_contracts.exports import EXPORT_ACTIVITY, export_workflow_id
from sbam_contracts.notifications import NotificationType
from sqlalchemy import (
    select,  # noqa: TID251 - the one claim query, tenant-keyed, FOR UPDATE SKIP LOCKED
)
from sqlalchemy.orm import Session

from sbam_api.audit.models import NotificationOutbox
from sbam_api.notifications.intent import INTENT_PREFIX
from sbam_api.notifications.service import Source, notify_project

BATCH: Final = 50
# Member-fan-out intent types. An unknown or future type is NOT picked up by default.
FAN_OUT: Final = frozenset({INTENT_PREFIX + "export_ready"})


@dataclass(frozen=True)
class Dispatched:
    intents: int = 0
    notifications: int = 0
    refused: int = 0


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


def dispatch(session: Session, tenant_id: uuid.UUID, *, now: datetime | None = None) -> Dispatched:
    """One transaction's worth (the caller commits): claim up to BATCH undispatched fan-out intents of this tenant."""
    now = now or datetime.now(UTC)
    claimed = session.scalars(
        select(NotificationOutbox)
        .where(
            NotificationOutbox.tenant_id == tenant_id,
            NotificationOutbox.dispatched_at.is_(None),
            NotificationOutbox.type.in_(FAN_OUT),
        )
        .order_by(NotificationOutbox.created_at, NotificationOutbox.id)
        .limit(BATCH)
        .with_for_update(skip_locked=True)
    ).all()
    delivered = refused = 0
    for intent in claimed:
        payload = intent.payload or {}
        project = _uuid(payload.get("project_id"))
        refs = payload.get("ref_ids") or []
        run = _uuid(refs[0]) if refs else None
        if (
            project is None or run is None
        ):  # a member fan-out needs a project and a reference: refused, closed
            intent.dispatched_at, intent.last_error = now, "refused: invalid intent"
            intent.attempts += 1
            refused += 1
            continue
        delivered += notify_project(
            session,
            tenant_id,
            type=NotificationType.EXPORT_READY,
            project_id=project,
            source=Source(export_workflow_id(run), EXPORT_ACTIVITY),
            workflow_id=_uuid(payload.get("workflow_id")),
        )
        intent.dispatched_at, intent.last_error = now, None
        intent.attempts += 1
    return Dispatched(len(claimed) - refused, delivered, refused)
