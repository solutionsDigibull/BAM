"""Drain the email outbox (ADR 0048, E-SMTP.5): claim, send, finalize.

The Temporal relay in the worker calls `drain_outbox` on a schedule and hands it `send`, the only
thing that touches SMTP. The API never imports the mail package, so `send` is injected and its
failures arrive as `TransientSendError` (worth retrying) or `PermanentSendError` (not).

How a run works
  1. **Claim.** Due rows are selected `FOR UPDATE SKIP LOCKED`, moved to SENDING with a lease
     (`next_attempt_at` = now + `LEASE`) and `attempt_count + 1`, and committed. No lock or
     transaction is held while SMTP answers, and two dispatchers never take the same row.
  2. **Send** each claimed row.
  3. **Finalize** in a new transaction, only if the row is still the claimed attempt:
     * delivered: SENT; `sent_at` set; token context and rendered body nulled.
     * transient failure: FAILED, retried after exponential backoff with jitter.
     * permanent failure, or `MAX_ATTEMPTS` reached: DEAD; token context and body nulled; an
       `EMAIL_FAILED` audit row (masked address and error class, never the token or the body).

A dispatcher that dies after claiming leaves rows in SENDING; once the lease expires the next run
takes them again and the retry counts as an attempt, so a message that crashes the sender is dead
after `MAX_ATTEMPTS` instead of looping. That is the one window where a message can be sent twice
(the process died after SMTP accepted it and before SENT was saved): delivery is at least once.

Nothing here logs an address, subject, token, body or SMTP detail: a log line names the row id, the
tenant, the attempt and an error class (`transient:connection`, `permanent:rejected:550`).
"""

import logging
import re
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final

from sbam_contracts.email_outbox import OutboxState
from sqlalchemy import null
from sqlalchemy.orm import Session, sessionmaker

from sbam_api.audit.repository import record
from sbam_api.db.base import utcnow
from sbam_api.email import repository
from sbam_api.email.models import EmailOutbox

log = logging.getLogger("sbam_api.email.dispatch")

EMAIL_FAILED: Final = "EMAIL_FAILED"  # the audit action of a message that ended DEAD
AUDIT_ENTITY: Final = "email_outbox"
SYSTEM_ACTOR: Final = "SYSTEM"

MAX_ATTEMPTS: Final = 5  # ADR 0048: the fifth failed attempt ends DEAD
BATCH: Final = 10  # rows per run; the schedule fires again soon
LEASE: Final = timedelta(minutes=15)  # longer than the activity's own timeout
BACKOFF_BASE: Final = timedelta(seconds=60)  # the first retry; doubles each attempt
BACKOFF_CAP: Final = timedelta(hours=1)
JITTER: Final = 0.25  # each delay varies by up to +/-25%, so retries do not arrive together

_KIND: Final = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_random = secrets.SystemRandom()


class SendError(Exception):
    """A send failed. `kind` is one lowercase word and `code` the SMTP reply code, if any.

    Neither carries the server's text (it can hold the recipient's address): `error_class` is
    exactly what reaches `last_error`, the audit row and the logs.
    """

    permanent = False

    def __init__(self, kind: str, code: int | None = None) -> None:
        self.kind = kind if _KIND.fullmatch(kind) else "error"  # one word, never free text
        self.code = code
        super().__init__(f"send {self.kind}" + (f" ({code})" if code is not None else ""))

    @property
    def error_class(self) -> str:
        label = "permanent" if self.permanent else "transient"
        return f"{label}:{self.kind}" + (f":{self.code}" if self.code is not None else "")


class TransientSendError(SendError):
    """Worth retrying later: the server was unreachable, slow or busy."""


class PermanentSendError(SendError):
    """Retrying will not help: the server or the message refused for good."""

    permanent = True


@dataclass(frozen=True)
class OutboxMessage:
    """One claimed row, as `send` sees it. `context` may hold a raw invitation token: it is shown
    to the sender only, and `repr` never prints it."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    to_email: str
    subject: str
    template: str
    context: dict[str, Any] = field(repr=False)
    attempt: int  # 1 for the first try

    def __repr__(self) -> str:
        return f"OutboxMessage(id={self.id}, attempt={self.attempt})"


Sender = Callable[[OutboxMessage], None]


@dataclass(frozen=True)
class DrainResult:
    sent: int = 0
    retried: int = 0
    dead: int = 0

    @property
    def total(self) -> int:
        return self.sent + self.retried + self.dead


def mask_address(address: str) -> str:
    """`jane@example.com` -> `j***@example.com`: enough to recognise, not to reuse."""
    local, at, domain = address.partition("@")
    if not at:
        return "***"
    return f"{local[:1]}***@{domain}"


def backoff(attempt: int, rng: Callable[[], float] = _random.random) -> timedelta:
    """The wait after failed attempt number `attempt` (1-based): doubling, capped, with jitter."""
    base = min(BACKOFF_CAP, BACKOFF_BASE * 2 ** max(attempt - 1, 0))
    return timedelta(seconds=base.total_seconds() * (1 + JITTER * (2 * rng() - 1)))


def drain_outbox(
    sessions: sessionmaker[Session],
    send: Sender,
    *,
    clock: Callable[[], datetime] = utcnow,
    rng: Callable[[], float] = _random.random,
    batch: int = BATCH,
    max_attempts: int = MAX_ATTEMPTS,
) -> DrainResult:
    """Send what is due. One failing message never stops the others; the next run retries it."""
    claimed = _claim(sessions, clock(), batch, max_attempts)
    sent = retried = dead = 0
    for message in claimed:
        outcome = _deliver(sessions, send, message, clock, rng, max_attempts)
        sent += outcome == OutboxState.SENT
        retried += outcome == OutboxState.FAILED
        dead += outcome == OutboxState.DEAD
    return DrainResult(sent=sent, retried=retried, dead=dead)


def _claim(
    sessions: sessionmaker[Session], now: datetime, batch: int, max_attempts: int
) -> list[OutboxMessage]:
    claimed: list[OutboxMessage] = []
    with sessions() as session:
        for row in repository.claim_due(session, now, batch):
            if row.state == OutboxState.SENDING and row.attempt_count >= max_attempts:
                # The last attempt died with its dispatcher: do not send it a sixth time.
                _end_dead(session, row, "permanent:lease_expired", row.attempt_count)
                log.warning("email dead: lease expired", extra=_ids(row, row.attempt_count))
                continue
            row.state = OutboxState.SENDING.value
            row.attempt_count += 1
            row.next_attempt_at = now + LEASE
            claimed.append(
                OutboxMessage(
                    id=row.id,
                    tenant_id=row.tenant_id,
                    to_email=row.to_email,
                    subject=row.subject,
                    template=row.template,
                    context=dict(row.context or {}),
                    attempt=row.attempt_count,
                )
            )
        session.commit()
    return claimed


def _deliver(
    sessions: sessionmaker[Session],
    send: Sender,
    message: OutboxMessage,
    clock: Callable[[], datetime],
    rng: Callable[[], float],
    max_attempts: int,
) -> OutboxState | None:
    error: SendError | None = None
    try:
        send(message)
    except SendError as exc:
        error = exc
    except Exception as exc:  # an unknown failure is retried; only its class is kept
        log.warning("email send crashed: %s", type(exc).__name__, extra=_message_ids(message))
        error = TransientSendError("unexpected")
    with sessions() as session:
        row = repository.get_for_update(session, message.id)
        if (
            row is None
            or row.state != OutboxState.SENDING
            or row.attempt_count != message.attempt  # the lease expired and another run took it
        ):
            log.warning("email outcome dropped: lease lost", extra=_message_ids(message))
            return None
        now = clock()
        if error is None:
            outcome = _end_sent(row, now)
        elif error.permanent or message.attempt >= max_attempts:
            _end_dead(session, row, error.error_class, message.attempt)
            outcome = OutboxState.DEAD
        else:
            row.state = OutboxState.FAILED.value
            row.next_attempt_at = now + backoff(message.attempt, rng)
            row.last_error = error.error_class
            outcome = OutboxState.FAILED
        session.commit()
    log.info(
        "email %s",
        outcome.value.lower(),
        extra={**_message_ids(message), "error": error.error_class if error else None},
    )
    return outcome


def _end_sent(row: EmailOutbox, now: datetime) -> OutboxState:
    row.state = OutboxState.SENT.value
    row.sent_at = now
    row.next_attempt_at = None
    row.last_error = None
    _forget_secrets(row)
    return OutboxState.SENT


def _end_dead(session: Session, row: EmailOutbox, error_class: str, attempts: int) -> None:
    row.state = OutboxState.DEAD.value
    row.next_attempt_at = None
    row.last_error = error_class
    _forget_secrets(row)
    record(
        session,
        tenant_id=row.tenant_id,
        actor_id=SYSTEM_ACTOR,
        action=EMAIL_FAILED,
        entity_type=AUDIT_ENTITY,
        entity_id=str(row.id),
        correlation_id=f"email-outbox:{row.id}",
        after={
            "kind": row.kind,
            "template": row.template,
            "to": mask_address(row.to_email),
            "error": error_class,
            "attempts": attempts,
        },
        idempotency_key=f"email-failed:{row.id}",
    )


def _forget_secrets(row: EmailOutbox) -> None:
    """A raw invitation token must not outlive the send: null the context and the body (SQL NULL,
    not JSON `null`). The idempotency key stays, for dedup and audit."""
    row.context = null()
    row.rendered_body = None


def _ids(row: EmailOutbox, attempt: int) -> dict[str, Any]:
    return {"outbox_id": str(row.id), "tenant_id": str(row.tenant_id), "attempt": attempt}


def _message_ids(message: OutboxMessage) -> dict[str, Any]:
    return {
        "outbox_id": str(message.id),
        "tenant_id": str(message.tenant_id),
        "attempt": message.attempt,
    }
