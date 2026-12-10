"""The `email_outbox` table: messages the API enqueues and the worker dispatcher drains (ADR 0048).

The API only enqueues; the Temporal worker relay (E-SMTP.5) claims rows with
`FOR UPDATE SKIP LOCKED`, renders `template` with `context` and sends them. `state` moves
PENDING -> SENDING -> SENT, or a transient failure -> FAILED (retried after `next_attempt_at` with
backoff+jitter) and a permanent failure / the attempt ceiling -> DEAD. On SENT or DEAD the `context`
and `rendered_body` (which may carry a raw invitation token) are nulled; `idempotency_key` makes a
retry a no-op, so a message is never sent twice. `last_error` holds a masked error class for the
admin dead-letter view — never a token, body or SMTP credential.
"""

from datetime import datetime
from typing import Any

from sbam_contracts.email_outbox import EmailKind, OutboxState
from sqlalchemy import JSON, Boolean, DateTime, Index, Integer, String, Text, false, literal_column
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, TenantOwned, status_check


class EmailOutbox(TenantOwned, Base):
    __tablename__ = "email_outbox"
    __table_args__ = (
        status_check(OutboxState, "state"),
        status_check(EmailKind, "kind"),
    )

    kind: Mapped[str] = mapped_column(String(20))
    to_email: Mapped[str] = mapped_column(String(254))
    subject: Mapped[str] = mapped_column(String(255))
    template: Mapped[str] = mapped_column(String(128))
    # Jinja2 template variables (may carry a raw token transiently); nulled on SENT/DEAD.
    context: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    rendered_body: Mapped[str | None] = mapped_column(Text)  # nulled on SENT/DEAD
    state: Mapped[str] = mapped_column(String(20), default=OutboxState.PENDING.value)
    idempotency_key: Mapped[str] = mapped_column(String(255))
    attempt_count: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
    # Retention never deletes a held record, whatever its state or age (ADR 0048, audit R19).
    legal_hold: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())


# A retry never double-sends the same logical message within a tenant.
Index(
    "uq_email_outbox_tenant_id_idempotency_key",
    EmailOutbox.tenant_id,
    EmailOutbox.idempotency_key,
    unique=True,
)
# The dispatcher's claim query: due rows by state and next_attempt_at.
Index("ix_email_outbox_state_next_attempt_at", EmailOutbox.state, EmailOutbox.next_attempt_at)

Index(
    "ix_email_outbox_retention",
    EmailOutbox.state,
    EmailOutbox.sent_at,
    EmailOutbox.updated_at,
    postgresql_where=literal_column("legal_hold = false AND state IN ('SENT','DEAD')"),
    sqlite_where=literal_column("legal_hold = 0 AND state IN ('SENT','DEAD')"),
)
