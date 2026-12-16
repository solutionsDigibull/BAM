# ruff: noqa: E501
"""The JOB side of a worker notification (C4a, docs/security/phase-c4-private-notification-authority-contract.md).

A job never writes `notifications` (a PRIVATE-actor store) and never lists a project's members. In its fenced
transaction it appends ONE intent to the append-only `notification_outbox`: `type` is
`notification_intent.<kind>`, the payload is ids only, and `audit_id` is the audit row that same activity wrote.
A PRIVATE relay later fans the intent out to the project's CURRENT members at delivery time."""

import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Final

from sqlalchemy.orm import Session

from sbam_api.audit.models import NotificationOutbox

INTENT_PREFIX: Final = "notification_intent."
KINDS: Final = frozenset(
    {"export_ready", "token_budget_alert"}
)  # one entry per worker notifier that has moved to intents


def append_intent(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    audit_id: uuid.UUID,
    kind: str,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID | None,
    ref_ids: Sequence[uuid.UUID],
    extra: Mapping[str, str | int] | None = None,
) -> NotificationOutbox:
    """Flushed, NOT committed (the activity's single commit owns it). Ids only: no content, no names.

    `extra` is for a kind whose dispatch needs more than ids: bounded enum identifiers and counts
    only (e.g. a budget level, a token count) -- never free text, names or document content. The
    relay recomputes any rendered copy (titles, bodies) from these at delivery time; nothing
    rendered ever crosses the outbox.
    """
    if kind not in KINDS:
        raise ValueError("unknown notification intent kind")
    if len(ref_ids) > 20:
        raise ValueError("an intent carries at most 20 reference ids")
    payload: dict[str, Any] = {
        "project_id": str(project_id),
        "workflow_id": None if workflow_id is None else str(workflow_id),
        "kind": kind,
        "ref_ids": [str(r) for r in ref_ids],
    }
    if extra:
        payload["extra"] = dict(extra)
    row = NotificationOutbox(
        tenant_id=tenant_id,
        audit_id=audit_id,
        type=INTENT_PREFIX + kind,
        payload=payload,
    )
    session.add(row)
    session.flush()
    return row
