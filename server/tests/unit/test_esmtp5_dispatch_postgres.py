"""E-SMTP.5: the dispatcher on real PostgreSQL, where `FOR UPDATE SKIP LOCKED` is not a no-op.

Needs a scratch superuser DSN in `SCHEMA_CHECK_TEST_DSN` (CI's unit job has one) and skips without
it; each test gets a database of its own, migrated to head and dropped afterwards.
"""

import os
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sbam_api.audit.models import AuditLog
from sbam_api.core.ids import uuid7
from sbam_api.email import repository
from sbam_api.email.dispatch import OutboxMessage, PermanentSendError, drain_outbox
from sbam_api.email.models import EmailOutbox
from sbam_contracts.email_outbox import EmailKind, OutboxState
from sqlalchemy import func, select, text
from test_419_llm_inflight_postgres import Db

DSN = os.environ.get("SCHEMA_CHECK_TEST_DSN")
pytestmark = pytest.mark.skipif(
    DSN is None, reason="SCHEMA_CHECK_TEST_DSN names no scratch PostgreSQL"
)
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
TENANT = uuid7()
TOKEN = "tok-SECRET-0123456789abcdefghijklmnopqrstuvwxyz"  # noqa: S105  a test fixture


@pytest.fixture
def db() -> Iterator[Db]:
    assert DSN is not None
    database = Db(DSN)
    yield database
    database.close()


def queue(db: Db, count: int) -> list[Any]:
    ids = []
    with db.sessions() as session:
        for n in range(count):
            row = EmailOutbox(
                tenant_id=TENANT,
                kind=EmailKind.INVITATION.value,
                to_email=f"user{n}@example.test",
                subject="Welcome",
                template="invitation",
                context={"accept_url": f"https://app.example.test/accept?token={TOKEN}"},
                rendered_body=f"open https://app.example.test/accept?token={TOKEN}",
                idempotency_key=f"key-{n}",
            )
            session.add(row)
            session.flush()
            ids.append(row.id)
        session.commit()
    return ids


def test_esmtp5_t20_two_claims_never_take_the_same_row(db: Db) -> None:
    ids = set(queue(db, 6))

    with db.sessions() as first, db.sessions() as second:
        mine = {row.id for row in repository.claim_due(first, NOW, 3)}  # locked, not committed
        theirs = {row.id for row in repository.claim_due(second, NOW, 10)}  # skips the locked ones

    assert len(mine) == 3 and len(theirs) == 3
    assert mine.isdisjoint(theirs) and mine | theirs == ids


def test_esmtp5_t21_parallel_dispatchers_send_every_message_exactly_once(db: Db) -> None:
    ids = set(queue(db, 12))
    sent: list[Any] = []
    lock = threading.Lock()
    start = threading.Barrier(4)

    def sender(message: OutboxMessage) -> None:
        with lock:
            sent.append(message.id)

    def dispatcher() -> None:
        start.wait()
        while drain_outbox(db.sessions, sender, clock=lambda: NOW, batch=2).total:
            pass

    threads = [threading.Thread(target=dispatcher) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert sorted(sent) == sorted(ids)  # each message once, none twice, none lost
    with db.sessions() as session:
        states = set(session.scalars(select(EmailOutbox.state)))
    assert states == {OutboxState.SENT.value}


def test_esmtp5_t22_a_sent_row_holds_sql_null_not_json_null_and_a_dead_one_is_audited(
    db: Db,
) -> None:
    sent_id, dead_id = queue(db, 2)

    def sender(message: OutboxMessage) -> None:
        if message.id == dead_id:
            raise PermanentSendError("rejected", 550)

    result = drain_outbox(db.sessions, sender, clock=lambda: NOW)

    assert (result.sent, result.dead) == (1, 1)
    with db.sessions() as session:
        for outbox_id in (sent_id, dead_id):
            empty = session.execute(
                text(
                    "SELECT context IS NULL, rendered_body IS NULL "
                    "FROM sbam.email_outbox WHERE id=:i"
                ),
                {"i": outbox_id},
            ).one()
            assert tuple(empty) == (True, True), outbox_id  # SQL NULL, not the JSON text `null`
        audit = session.scalars(select(AuditLog).where(AuditLog.action == "EMAIL_FAILED")).one()
        assert audit.entity_id == str(dead_id) and audit.tenant_id == TENANT
        assert TOKEN not in str(audit.after)
        assert session.scalar(select(func.count()).select_from(EmailOutbox)) == 2
