"""The email outbox: the shape the API enqueues and the worker dispatcher drains (ADR 0048).

This module is **internal** — it is not part of the public API/TS surface, so it is not in
`registry.ROOTS` and no schema or TypeScript is generated for it. It lives in `sbam_contracts`
because the enqueue shape is shared between the API (which enqueues) and the Temporal worker relay
(which sends), and a contract model is never duplicated.

Rules worth knowing
  * The worker is the only place that opens SMTP and holds the credentials; the API only enqueues.
  * `state` is one of `OutboxState`. A transient failure is retried with backoff+jitter; a permanent
    failure (5xx) or the attempt ceiling moves the row to DEAD.
  * The raw token (if any) lives in `context` only transiently: the DB row's token and rendered body
    are nulled once the message reaches `sent` or `dead`, and neither is ever logged.
  * `idempotency_key` makes a retry a no-op: a message already sent is never sent twice.
"""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sbam_contracts.identity import Email

SUBJECT_MAX = 255
TEMPLATE_MAX = 128
IDEMPOTENCY_KEY_MAX = 255


class OutboxState(StrEnum):
    PENDING = "PENDING"  # queued, waiting for the dispatcher
    SENDING = "SENDING"  # claimed by a dispatcher run (FOR UPDATE SKIP LOCKED)
    SENT = "SENT"  # delivered to the SMTP server; token and body nulled
    FAILED = "FAILED"  # a transient failure; retried after next_attempt_at (backoff+jitter)
    DEAD = "DEAD"  # permanent fail or attempt ceiling; EMAIL_FAILED audited, token+body nulled


class EmailKind(StrEnum):
    INVITATION = "INVITATION"  # the BAM account-invitation email (ADR 0048)
    ACCOUNT_APPROVAL = (
        "ACCOUNT_APPROVAL"  # the five-minute privileged-account approval code (ADR 0050)
    )


class EmailMessage(BaseModel):
    """What the API hands the outbox. `context` holds the Jinja2 template variables (which may carry
    a raw invitation token transiently); the dispatcher renders `template` with it under
    `server/templates`. No SMTP detail here — the transport is the worker's, from `SBAM_SMTP_*`."""

    model_config = ConfigDict(extra="forbid")

    kind: EmailKind
    to: Email
    subject: str = Field(max_length=SUBJECT_MAX)
    template: str = Field(min_length=1, max_length=TEMPLATE_MAX)
    context: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str = Field(max_length=IDEMPOTENCY_KEY_MAX)

    @field_validator("subject")
    @classmethod
    def _subject_header(cls, value: str) -> str:
        if any(ord(c) < 32 or 127 <= ord(c) <= 159 or c in "\u2028\u2029" for c in value):
            raise ValueError("subject must not contain controls or line separators")
        return value

    @field_validator("template")
    @classmethod
    def _template_identifier(cls, value: str) -> str:
        if any(not c.isascii() or not (c.isalnum() or c in "_-") for c in value):
            raise ValueError("template must be a plain catalog identifier")
        return value
