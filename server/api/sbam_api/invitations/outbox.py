"""Enqueue a message into `email_outbox` (ADR 0048). The API only enqueues; the worker sends.

`enqueue` is idempotent per (tenant, idempotency_key): a retry returns the row already queued, so a
message is never queued twice. The subject is checked for header-injection characters (chaos
finding F-001): CR, LF, U+2028/U+2029, NEL and every other control character are refused.
"""

import unicodedata

from sbam_contracts.email_outbox import EmailMessage, OutboxState

from sbam_api.db.base import utcnow
from sbam_api.email.models import EmailOutbox
from sbam_api.invitations.repository import EmailOutboxRepository

_LINE_BREAKS = {"\r", "\n", "\u2028", "\u2029", "\u0085", "\x0b", "\x0c"}


class UnsafeSubject(ValueError):  # noqa: N818 - reads as the rejection it is
    """The subject carries a line break or control character."""


def check_subject(subject: str) -> str:
    if not subject.strip():
        raise UnsafeSubject("subject is empty")
    for ch in subject:
        if ch in _LINE_BREAKS or unicodedata.category(ch) in {"Cc", "Cf", "Zl", "Zp"}:
            raise UnsafeSubject("subject has a line break or control character")
    return subject


def enqueue(
    repo: EmailOutboxRepository, message: EmailMessage, *, created_by: str | None = None
) -> EmailOutbox:
    """Queue `message` PENDING and due now. The caller commits (with whatever else it changed)."""
    check_subject(message.subject)
    existing = repo.by_key(message.idempotency_key)
    if existing is not None:
        return existing
    return repo.add(
        EmailOutbox(
            kind=message.kind.value,
            to_email=message.to,
            subject=message.subject,
            template=message.template,
            context=dict(message.context),
            state=OutboxState.PENDING.value,
            idempotency_key=message.idempotency_key,
            attempt_count=0,
            next_attempt_at=utcnow(),
            created_by=created_by,
        )
    )
