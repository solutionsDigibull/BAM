"""E-SMTP.5 (ADR 0048): `drain_outbox` claims, sends and finalizes the email outbox.

SQLite here (the `sbam` schema translated away); `FOR UPDATE SKIP LOCKED` is a no-op on SQLite and
is proved on PostgreSQL in `test_esmtp5_dispatch_postgres.py`. Test IDs: T01 sent .. T16 tenants.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sbam_api.audit.models import AuditLog
from sbam_api.core.ids import uuid7
from sbam_api.email import repository
from sbam_api.email.dispatch import (
    BACKOFF_BASE,
    BACKOFF_CAP,
    EMAIL_FAILED,
    LEASE,
    MAX_ATTEMPTS,
    OutboxMessage,
    PermanentSendError,
    SendError,
    TransientSendError,
    backoff,
    drain_outbox,
    mask_address,
)
from sbam_api.email.models import EmailOutbox
from sbam_contracts.email_outbox import EmailKind, OutboxState
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
T1, T2 = uuid7(), uuid7()
TOKEN = "tok-SECRET-0123456789abcdefghijklmnopqrstuvwxyz"  # noqa: S105  a test fixture
ADDRESS = "jane.doe@example.test"
SUBJECT = "You are invited to Acme (private subject)"
MID = lambda: 0.5  # noqa: E731  jitter 0: exactly the base delay


def sessions() -> sessionmaker[Session]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        execution_options={"schema_translate_map": {"sbam": None}},
    )
    EmailOutbox.metadata.create_all(
        engine,
        tables=[EmailOutbox.__table__, AuditLog.__table__],  # type: ignore[list-item]
    )
    return sessionmaker(engine, expire_on_commit=False)


class Clock:
    def __init__(self, at: datetime = NOW) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def advance(self, delta: timedelta) -> None:
        self.at += delta


def add(db: sessionmaker[Session], **over: Any) -> Any:
    fields: dict[str, Any] = {
        "tenant_id": T1,
        "kind": EmailKind.INVITATION.value,
        "to_email": ADDRESS,
        "subject": SUBJECT,
        "template": "invitation",
        "context": {"accept_url": f"https://app.example.test/accept?token={TOKEN}"},
        "rendered_body": f"Hello, open https://app.example.test/accept?token={TOKEN}",
        "idempotency_key": f"key-{uuid7()}",
    }
    fields.update(over)
    with db() as session:
        row = EmailOutbox(**fields)
        session.add(row)
        session.commit()
        return row.id


def row_of(db: sessionmaker[Session], outbox_id: Any) -> EmailOutbox:
    with db() as session:
        row = session.get(EmailOutbox, outbox_id)
        assert row is not None
        return row


def sql_null(db: sessionmaker[Session], outbox_id: Any, column: str) -> bool:
    """True when the column is SQL NULL (not the JSON text `null`)."""
    with db() as session:
        value = session.execute(
            text(f"SELECT {column} IS NULL FROM email_outbox WHERE id = :i"),  # noqa: S608
            {"i": outbox_id.hex},
        ).scalar_one()
    return bool(value)


def audits(db: sessionmaker[Session]) -> list[AuditLog]:
    with db() as session:
        return list(session.scalars(select(AuditLog).order_by(AuditLog.at)))


def ok(_: OutboxMessage) -> None:
    return None


def failing(error: Exception) -> Callable[[OutboxMessage], None]:
    def send(_: OutboxMessage) -> None:
        raise error

    return send


def aware(value: datetime | None) -> datetime:
    assert value is not None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


# --- T01..T02: the happy path and a transient failure ---


def test_esmtp5_t01_a_delivered_message_is_sent_and_forgets_its_token_and_body() -> None:
    db, clock = sessions(), Clock()
    outbox_id = add(db)
    seen: list[OutboxMessage] = []

    result = drain_outbox(db, seen.append, clock=clock)

    assert (result.sent, result.retried, result.dead) == (1, 0, 0)
    [message] = seen
    assert message.to_email == ADDRESS and message.attempt == 1
    assert TOKEN in str(message.context)  # the sender gets the context
    row = row_of(db, outbox_id)
    assert row.state == OutboxState.SENT and aware(row.sent_at) == NOW
    assert row.attempt_count == 1 and row.next_attempt_at is None and row.last_error is None
    assert sql_null(db, outbox_id, "context") and sql_null(db, outbox_id, "rendered_body")
    assert row.idempotency_key  # kept: dedup and audit


def test_esmtp5_t02_a_transient_failure_is_retried_later_and_keeps_the_context() -> None:
    db, clock = sessions(), Clock()
    outbox_id = add(db)

    result = drain_outbox(db, failing(TransientSendError("connection")), clock=clock, rng=MID)

    assert (result.sent, result.retried, result.dead) == (0, 1, 0)
    row = row_of(db, outbox_id)
    assert row.state == OutboxState.FAILED and row.attempt_count == 1
    assert aware(row.next_attempt_at) == NOW + BACKOFF_BASE
    assert row.last_error == "transient:connection"
    assert row.context and TOKEN in str(row.context)  # needed for the retry
    assert audits(db) == []  # not dead yet


# --- T03: backoff with jitter ---


def test_esmtp5_t03_backoff_doubles_is_capped_and_jittered() -> None:
    assert [backoff(n, MID) for n in (1, 2, 3, 4)] == [
        BACKOFF_BASE * 1,
        BACKOFF_BASE * 2,
        BACKOFF_BASE * 4,
        BACKOFF_BASE * 8,
    ]
    assert backoff(30, MID) == BACKOFF_CAP
    low, high = backoff(1, lambda: 0.0), backoff(1, lambda: 1.0)
    assert low < BACKOFF_BASE < high
    assert low == BACKOFF_BASE * 0.75 and high == BACKOFF_BASE * 1.25


# --- T04: a failed message waits for its time ---


def test_esmtp5_t04_a_failed_message_is_not_retried_before_its_time() -> None:
    db, clock = sessions(), Clock()
    outbox_id = add(db)
    drain_outbox(db, failing(TransientSendError("busy", 421)), clock=clock, rng=MID)
    calls: list[OutboxMessage] = []

    assert drain_outbox(db, calls.append, clock=clock).total == 0  # too early
    clock.advance(BACKOFF_BASE - timedelta(seconds=1))
    assert drain_outbox(db, calls.append, clock=clock).total == 0
    clock.advance(timedelta(seconds=1))
    result = drain_outbox(db, calls.append, clock=clock)

    assert result.sent == 1 and [m.attempt for m in calls] == [2]
    assert row_of(db, outbox_id).state == OutboxState.SENT


# --- T05..T06: dead letters ---


def test_esmtp5_t05_the_fifth_transient_failure_ends_dead_with_an_audit() -> None:
    db, clock = sessions(), Clock()
    outbox_id = add(db)
    error = failing(TransientSendError("connection"))

    for attempt in range(1, MAX_ATTEMPTS):
        result = drain_outbox(db, error, clock=clock, rng=MID)
        assert result.retried == 1, attempt
        assert row_of(db, outbox_id).state == OutboxState.FAILED
        clock.advance(BACKOFF_CAP + timedelta(minutes=1))
    last = drain_outbox(db, error, clock=clock, rng=MID)

    assert (last.sent, last.retried, last.dead) == (0, 0, 1)
    row = row_of(db, outbox_id)
    assert row.state == OutboxState.DEAD and row.attempt_count == MAX_ATTEMPTS
    assert row.last_error == "transient:connection" and row.next_attempt_at is None
    assert sql_null(db, outbox_id, "context") and sql_null(db, outbox_id, "rendered_body")
    [audit] = audits(db)
    assert audit.action == EMAIL_FAILED and audit.tenant_id == T1 and audit.actor_id == "SYSTEM"
    assert audit.entity_type == "email_outbox" and audit.entity_id == str(outbox_id)
    assert audit.after == {
        "kind": "INVITATION",
        "template": "invitation",
        "to": "j***@example.test",
        "error": "transient:connection",
        "attempts": MAX_ATTEMPTS,
    }
    assert drain_outbox(db, ok, clock=clock).total == 0  # a dead letter is never retried


def test_esmtp5_t06_a_permanent_failure_is_dead_at_once() -> None:
    db, clock = sessions(), Clock()
    outbox_id = add(db)

    result = drain_outbox(db, failing(PermanentSendError("rejected", 550)), clock=clock)

    assert (result.sent, result.retried, result.dead) == (0, 0, 1)
    row = row_of(db, outbox_id)
    assert row.state == OutboxState.DEAD and row.attempt_count == 1
    assert row.last_error == "permanent:rejected:550"
    assert sql_null(db, outbox_id, "context") and sql_null(db, outbox_id, "rendered_body")
    [audit] = audits(db)
    assert audit.after is not None and audit.after["error"] == "permanent:rejected:550"


# --- T07: idempotency ---


def test_esmtp5_t07_a_sent_or_dead_message_is_never_sent_again() -> None:
    db, clock = sessions(), Clock()
    add(db)
    add(db)
    calls: list[OutboxMessage] = []

    def sender(message: OutboxMessage) -> None:
        calls.append(message)
        if len(calls) == 2:
            raise PermanentSendError("rejected", 550)

    first = drain_outbox(db, sender, clock=clock)
    clock.advance(timedelta(days=2))
    second = drain_outbox(db, sender, clock=clock)

    assert (first.sent, first.dead) == (1, 1) and second.total == 0
    assert len(calls) == 2  # one send per message, however many runs


# --- T08: nothing secret is logged or stored ---


def _logged(caplog: pytest.LogCaptureFixture) -> str:
    parts: list[str] = []
    for record in caplog.records:
        parts.append(record.getMessage())
        parts.extend(str(v) for v in record.__dict__.values())
    return "\n".join(parts)


@pytest.mark.parametrize(
    "send",
    [
        ok,
        failing(TransientSendError("connection")),
        failing(PermanentSendError("rejected", 550)),
        failing(RuntimeError(f"boom {ADDRESS} {TOKEN}")),
    ],
    ids=["sent", "transient", "permanent", "unexpected"],
)
def test_esmtp5_t08_logs_and_last_error_never_hold_the_token_body_or_address(
    send: Callable[[OutboxMessage], None], caplog: pytest.LogCaptureFixture
) -> None:
    db = sessions()
    outbox_id = add(db)
    with caplog.at_level(logging.DEBUG):
        drain_outbox(db, send, clock=Clock())

    logged = _logged(caplog)
    assert caplog.records, "a run says what it did"
    for secret in (TOKEN, ADDRESS, "jane.doe", SUBJECT, "private subject", "Hello, open"):
        assert secret not in logged, secret
    assert str(outbox_id) in logged  # the row id is how an operator finds it
    row = row_of(db, outbox_id)
    for secret in (TOKEN, ADDRESS):
        assert secret not in (row.last_error or "")
    for audit in audits(db):
        assert TOKEN not in str(audit.after) and ADDRESS not in str(audit.after)


def test_esmtp5_t08b_a_message_and_a_send_error_never_print_their_contents() -> None:
    message = OutboxMessage(uuid7(), T1, ADDRESS, SUBJECT, "invitation", {"t": TOKEN}, 1)
    assert TOKEN not in repr(message) and ADDRESS not in repr(message)
    error = SendError(f"to {ADDRESS}", 550)  # a kind that is not one word is replaced
    assert error.kind == "error" and ADDRESS not in str(error) and ADDRESS not in error.error_class


# --- T09..T10: leases ---


def test_esmtp5_t09_a_live_lease_is_left_alone_and_an_expired_one_is_retaken() -> None:
    db, clock = sessions(), Clock()
    outbox_id = add(
        db, state=OutboxState.SENDING.value, attempt_count=1, next_attempt_at=NOW + LEASE
    )
    calls: list[OutboxMessage] = []

    assert drain_outbox(db, calls.append, clock=clock).total == 0  # another run holds it
    clock.advance(LEASE)
    result = drain_outbox(db, calls.append, clock=clock)

    assert result.sent == 1 and [m.attempt for m in calls] == [2]  # the retake counts as a try
    assert row_of(db, outbox_id).state == OutboxState.SENT


def test_esmtp5_t09b_a_message_that_keeps_killing_its_sender_is_dead_not_resent() -> None:
    db, clock = sessions(), Clock()
    outbox_id = add(
        db, state=OutboxState.SENDING.value, attempt_count=MAX_ATTEMPTS, next_attempt_at=NOW
    )
    calls: list[OutboxMessage] = []

    result = drain_outbox(db, calls.append, clock=clock)

    assert calls == [] and result.total == 0  # never sent a sixth time
    row = row_of(db, outbox_id)
    assert row.state == OutboxState.DEAD and row.last_error == "permanent:lease_expired"
    assert sql_null(db, outbox_id, "context")
    [audit] = audits(db)
    assert audit.action == EMAIL_FAILED


def test_esmtp5_t10_an_outcome_is_dropped_when_the_lease_was_lost_meanwhile() -> None:
    db, clock = sessions(), Clock()
    outbox_id = add(db)

    def slow(_: OutboxMessage) -> None:
        # While this send runs, the lease expires and another run takes the row (attempt 2).
        with db() as session:
            row = session.get(EmailOutbox, outbox_id)
            assert row is not None
            row.attempt_count = 2
            session.commit()

    result = drain_outbox(db, slow, clock=clock)

    assert result.total == 0
    row = row_of(db, outbox_id)
    assert row.state == OutboxState.SENDING and row.attempt_count == 2  # the other run decides


# --- T11..T13: robustness, ordering ---


def test_esmtp5_t11_an_unexpected_error_is_retried_and_only_its_class_is_kept() -> None:
    db = sessions()
    outbox_id = add(db)

    result = drain_outbox(db, failing(RuntimeError(f"{ADDRESS} {TOKEN}")), clock=Clock(), rng=MID)

    assert result.retried == 1
    assert row_of(db, outbox_id).last_error == "transient:unexpected"


def test_esmtp5_t12_one_failing_message_does_not_stop_the_others() -> None:
    db, clock = sessions(), Clock()
    first, second = add(db, idempotency_key="a"), add(db, idempotency_key="b")

    def sender(message: OutboxMessage) -> None:
        if message.id == first:
            raise PermanentSendError("rejected", 550)

    result = drain_outbox(db, sender, clock=clock)

    assert (result.sent, result.dead) == (1, 1)
    assert row_of(db, first).state == OutboxState.DEAD
    assert row_of(db, second).state == OutboxState.SENT


def test_esmtp5_t13_a_run_takes_the_oldest_due_messages_up_to_the_batch() -> None:
    db, clock = sessions(), Clock()
    ids = [add(db, idempotency_key=f"k{n}") for n in range(5)]
    order: list[Any] = []

    drain_outbox(db, lambda m: order.append(m.id), clock=clock, batch=3)
    assert order == ids[:3]
    drain_outbox(db, lambda m: order.append(m.id), clock=clock, batch=3)
    assert order == ids


# --- T14..T16: addresses, tenants, the query ---


def test_esmtp5_t14_an_address_is_masked_to_its_first_letter_and_domain() -> None:
    assert mask_address("jane.doe@example.test") == "j***@example.test"
    assert mask_address("x@y.test") == "x***@y.test"
    assert mask_address("no-at-sign") == "***"


def test_esmtp5_t15_the_dispatcher_serves_every_tenant_and_audits_under_the_rows_tenant() -> None:
    db, clock = sessions(), Clock()
    a = add(db, tenant_id=T1, idempotency_key="a")
    b = add(db, tenant_id=T2, idempotency_key="b")

    result = drain_outbox(db, failing(PermanentSendError("rejected", 550)), clock=clock)

    assert result.dead == 2
    assert {x.tenant_id for x in audits(db)} == {T1, T2}
    assert {row_of(db, a).tenant_id, row_of(db, b).tenant_id} == {T1, T2}


def test_esmtp5_t16_the_claim_query_takes_only_due_pending_failed_and_expired_rows() -> None:
    db = sessions()
    add(db, state=OutboxState.SENT.value)
    add(db, state=OutboxState.DEAD.value)
    add(db, state=OutboxState.FAILED.value, next_attempt_at=NOW + timedelta(minutes=1))
    add(db, state=OutboxState.SENDING.value, attempt_count=1, next_attempt_at=NOW + LEASE)
    add(db, deleted_at=NOW)
    pending = add(db)
    failed = add(db, state=OutboxState.FAILED.value, next_attempt_at=NOW)
    expired = add(db, state=OutboxState.SENDING.value, attempt_count=1, next_attempt_at=NOW)

    with db() as session:
        rows = repository.claim_due(session, NOW, 10)

    assert {r.id for r in rows} == {pending, failed, expired}
