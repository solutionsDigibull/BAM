"""Provider-independent email: the outbox table and its dispatcher (ADR 0048).

    models.py      the `email_outbox` table
    repository.py  the dispatcher's queries (claim with `FOR UPDATE SKIP LOCKED`)
    dispatch.py    `drain_outbox`: claim, send through an injected sender, finalize

The API only enqueues. The worker's relay calls `drain_outbox` with a sender built on its SMTP
transport; nothing in the API imports the mail package or opens SMTP.
"""

from sbam_api.email.dispatch import (
    DrainResult,
    OutboxMessage,
    PermanentSendError,
    Sender,
    SendError,
    TransientSendError,
    drain_outbox,
)

__all__ = [
    "DrainResult",
    "OutboxMessage",
    "PermanentSendError",
    "SendError",
    "Sender",
    "TransientSendError",
    "drain_outbox",
]
