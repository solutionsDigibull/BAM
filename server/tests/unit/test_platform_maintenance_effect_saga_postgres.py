# ruff: noqa: S106, S608, E501, RUF100
"""platform_maintenance `external_effect_saga` writers on real PostgreSQL (owned fixture): audit/outbox.py
(dispatch_pending/work), email/dispatch.py (_claim/_deliver), invitations/outbox.py (enqueue) and
notifications/sink.py (InAppSink.send). §9 evidence per writer-migration-patterns.md: positive,
negative and concurrency, for each of the 6 writers.

no0x = notification outbox dispatch (the real gap this branch fixes: claim is now durable, via
migration 0121's `claimed_at`, before any external effect is attempted — see audit/outbox.py's
module docstring). eo0x = email outbox drain (already conformed; evidence only, no code change).
io0x = invitations enqueue. ns0x = notification sink (InAppSink), already idempotent at its own
layer via `on_conflict_do_nothing`.
"""

import json
import threading
import uuid
from typing import Any

import psycopg
import pytest

# Priming this import first avoids a pre-existing identity<->invitations circular import
# (invitations.router -> identity.router -> identity.approval_router ->
# invitations.router._config, mid-init): not this branch's bug, flagged separately, not fixed here.
import sbam_api.identity  # noqa: F401
from sbam_api.audit import outbox as audit_outbox
from sbam_api.audit.repository import claim_pending_outbox, record
from sbam_api.core.ids import uuid7
from sbam_api.db.base import utcnow
from sbam_api.db.repository import TenantContext
from sbam_api.db.session import make_engine
from sbam_api.email import dispatch as email_dispatch
from sbam_api.email.dispatch import PermanentSendError
from sbam_api.email.models import EmailOutbox
from sbam_api.invitations.outbox import enqueue
from sbam_api.invitations.repository import EmailOutboxRepository
from sbam_api.notifications.sink import InAppSink
from sbam_contracts.email_outbox import EmailKind, EmailMessage, OutboxState
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import PA, A, migrate

pytest_plugins = ("test_project_tenant_root_postgres",)

ADMIN = uuid.uuid4()


@pytest.fixture
def sessions(root_db: str) -> sessionmaker[Session]:
    """Head schema (0120), a tenant/project already seeded by the template, plus one ACTIVE
    `sbam-admin` user so `notify_project`'s admin fan-out (GENERATION_FAILED is an ADMIN_TYPE) has
    someone to write to. A plain (non-routed) sessionmaker: these writers take a sessionmaker
    directly and `run_per_tenant`'s legacy branch (routing off) is exactly this shape."""
    migrate(root_db, "upgrade", "head")
    with psycopg.connect(root_db, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,portal_roles,status,row_version) "
            "VALUES(%s,%s,%s,ARRAY['sbam-admin'],'ACTIVE',1)",
            (ADMIN, A, str(ADMIN)),
        )
    engine = make_engine(root_db, poolclass=NullPool)
    return sessionmaker(engine)


def _audit_row(session: Session, marker: str) -> uuid.UUID:
    row = record(
        session,
        tenant_id=A,
        actor_id="SYSTEM",
        action="TEST_EVENT",
        entity_type="test",
        entity_id=marker,
        correlation_id=f"test:{marker}",
        idempotency_key=f"test:{marker}",
    )
    session.commit()
    return row.id


def _outbox_row(sessions: sessionmaker[Session], marker: str) -> uuid.UUID:
    """A notification_outbox row ready to dispatch: GENERATION_FAILED (an ADMIN_TYPE) so the admin
    seeded by `sessions` is the recipient, no project membership needed."""
    with sessions() as session:
        audit_id = _audit_row(session, marker)
        oid = uuid7()
        session.execute(
            text(
                "INSERT INTO sbam.notification_outbox(id,tenant_id,audit_id,type,payload,attempts) "
                "VALUES(:id,:tenant_id,:audit_id,:type,CAST(:payload AS jsonb),0)"
            ),
            {
                "id": oid,
                "tenant_id": A,
                "audit_id": audit_id,
                "type": "pipeline.failed",
                "payload": json.dumps({"project_id": str(PA)}),
            },
        )
        session.commit()
    return oid


def _notifications_count(sessions: sessionmaker[Session]) -> int:
    with sessions() as session:
        return int(session.execute(text("SELECT count(*) FROM sbam.notifications")).scalar() or 0)


def _dispatched_at(sessions: sessionmaker[Session], oid: uuid.UUID) -> Any:
    with sessions() as session:
        return session.execute(
            text("SELECT dispatched_at FROM sbam.notification_outbox WHERE id=:id"), {"id": oid}
        ).scalar()


def _item(oid: uuid.UUID) -> audit_outbox.OutboxItem:
    """Not claimed through `dispatch_pending` here: these tests call the sink directly, and
    `InAppSink.send` never reads `attempt` (only `_dispatch_one`'s finalize does)."""
    return audit_outbox.OutboxItem(oid, A, "pipeline.failed", {"project_id": str(PA)})


def test_no01_a_pending_row_dispatches_exactly_once(sessions: sessionmaker[Session]) -> None:
    oid = _outbox_row(sessions, "no01")
    sent = audit_outbox.dispatch_pending(sessions, InAppSink(sessions))
    assert sent == 1
    assert _notifications_count(sessions) == 1
    assert _dispatched_at(sessions, oid) is not None
    again = audit_outbox.dispatch_pending(sessions, InAppSink(sessions))
    assert again == 0  # already dispatched: not reselected
    assert _notifications_count(sessions) == 1


def test_no02_a_handled_failure_releases_the_claim_and_retries_right_away(
    sessions: sessionmaker[Session],
) -> None:
    class FailingSink:
        def send(self, item: audit_outbox.OutboxItem) -> None:
            raise RuntimeError("sink down")

    oid = _outbox_row(sessions, "no02")
    sent = audit_outbox.dispatch_pending(sessions, FailingSink())
    assert sent == 0
    assert _dispatched_at(sessions, oid) is None  # the claim committed; the send did not
    with sessions() as session:
        claimed, attempts, last_error = session.execute(
            text(
                "SELECT claimed_at, attempts, last_error FROM sbam.notification_outbox WHERE id=:id"
            ),
            {"id": oid},
        ).one()
        assert claimed is None and attempts == 1 and last_error == "RuntimeError"
    # The failure was handled (we know the outcome), so the very next pass may retry - no wait.
    retried = audit_outbox.dispatch_pending(sessions, InAppSink(sessions))
    assert retried == 1
    assert _notifications_count(sessions) == 1


def test_no02b_an_unrecovered_claim_waits_out_its_lease_before_a_retry(
    sessions: sessionmaker[Session],
) -> None:
    """Unlike a handled failure (no02), a dispatcher that never reaches finalize (crashed, or is
    still mid-send) leaves the claim held: its outcome is genuinely unknown, so a second pass must
    not redeliver until the lease goes stale."""
    oid = _outbox_row(sessions, "no02b")
    with sessions() as session:
        claimed = claim_pending_outbox(session, 100, utcnow(), audit_outbox.CLAIM_STALE)
        assert len(claimed) == 1
        session.commit()  # the claim is durable; nothing ever finalizes it (simulated crash)
    again = audit_outbox.dispatch_pending(sessions, InAppSink(sessions))
    assert again == 0  # held claim, not stale yet: left alone
    with sessions() as session:
        session.execute(
            text(
                "UPDATE sbam.notification_outbox SET claimed_at = claimed_at - INTERVAL '10 minutes' "
                "WHERE id=:id"
            ),
            {"id": oid},
        )
        session.commit()
    retried = audit_outbox.dispatch_pending(sessions, InAppSink(sessions))
    assert retried == 1
    assert _notifications_count(sessions) == 1


def test_no03_concurrent_dispatchers_send_the_row_once(sessions: sessionmaker[Session]) -> None:
    _outbox_row(sessions, "no03")
    barrier = threading.Barrier(2)
    results: list[int] = []
    errors: list[BaseException] = []

    def go() -> None:
        try:
            barrier.wait(timeout=10)
            results.append(audit_outbox.dispatch_pending(sessions, InAppSink(sessions)))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors, errors
    assert sorted(results) == [0, 1]  # FOR UPDATE SKIP LOCKED: only one claimer ever gets the row
    assert _notifications_count(sessions) == 1


def _pending_email(sessions: sessionmaker[Session], marker: str) -> uuid.UUID:
    with sessions() as session:
        ctx = TenantContext(A)
        row = enqueue(
            EmailOutboxRepository(session, ctx),
            EmailMessage(
                kind=EmailKind.INVITATION,
                to=f"{marker}@example.com",
                subject=f"subject {marker}",
                template="invite",
                context={"token": "shh"},
                idempotency_key=f"eo:{marker}",
            ),
        )
        session.commit()
        return row.id


def test_eo01_a_pending_message_sends_exactly_once(sessions: sessionmaker[Session]) -> None:
    eid = _pending_email(sessions, "eo01")
    sent: list[Any] = []
    result = email_dispatch.drain_outbox(sessions, sent.append)
    assert result.sent == 1 and result.total == 1
    assert len(sent) == 1 and sent[0].id == eid
    with sessions() as session:
        row = session.get(EmailOutbox, eid)
        assert row is not None
        assert row.state == OutboxState.SENT.value
        assert row.sent_at is not None
        assert row.context is None and row.rendered_body is None  # secrets forgotten
    again = email_dispatch.drain_outbox(sessions, sent.append)
    assert again.total == 0  # SENT rows are never due again
    assert len(sent) == 1


def test_eo02_a_permanent_failure_ends_dead_with_one_audit_row_and_0_resends(
    sessions: sessionmaker[Session],
) -> None:
    eid = _pending_email(sessions, "eo02")

    def rejecting(_: Any) -> None:
        raise PermanentSendError("rejected", 550)

    result = email_dispatch.drain_outbox(sessions, rejecting)
    assert result.dead == 1 and result.sent == 0
    with sessions() as session:
        row = session.get(EmailOutbox, eid)
        assert row is not None and row.state == OutboxState.DEAD.value
        count = session.execute(
            text(
                "SELECT count(*) FROM sbam.audit_log WHERE action='EMAIL_FAILED' AND entity_id=:id"
            ),
            {"id": str(eid)},
        ).scalar()
        assert count == 1
    again = email_dispatch.drain_outbox(sessions, rejecting)
    assert again.total == 0  # DEAD is terminal: never retried, never a second audit row


def test_eo03_concurrent_drains_send_the_row_once(sessions: sessionmaker[Session]) -> None:
    _pending_email(sessions, "eo03")
    barrier = threading.Barrier(2)
    sent: list[Any] = []
    lock = threading.Lock()
    errors: list[BaseException] = []

    def record_send(message: Any) -> None:
        with lock:
            sent.append(message)

    def go() -> None:
        try:
            barrier.wait(timeout=10)
            email_dispatch.drain_outbox(sessions, record_send)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors, errors
    assert len(sent) == 1  # claim_due's FOR UPDATE SKIP LOCKED: only one dispatcher ever claims it


def test_io01_enqueue_adds_one_row(sessions: sessionmaker[Session]) -> None:
    with sessions() as session:
        ctx = TenantContext(A)
        row = enqueue(
            EmailOutboxRepository(session, ctx),
            EmailMessage(
                kind=EmailKind.INVITATION,
                to="io01@example.com",
                subject="hello",
                template="invite",
                context={},
                idempotency_key="io01-key",
            ),
        )
        session.commit()
        assert row.state == OutboxState.PENDING.value
        count = session.execute(
            text("SELECT count(*) FROM sbam.email_outbox WHERE idempotency_key='io01-key'")
        ).scalar()
        assert count == 1


def test_io02_a_retry_with_the_same_key_returns_the_same_row_not_a_second_one(
    sessions: sessionmaker[Session],
) -> None:
    msg = EmailMessage(
        kind=EmailKind.INVITATION,
        to="io02@example.com",
        subject="hello",
        template="invite",
        context={},
        idempotency_key="io02-key",
    )
    with sessions() as session:
        ctx = TenantContext(A)
        first = enqueue(EmailOutboxRepository(session, ctx), msg)
        session.commit()
        first_id = first.id
    with sessions() as session:
        ctx = TenantContext(A)
        second = enqueue(EmailOutboxRepository(session, ctx), msg)
        session.commit()
        assert second.id == first_id
        count = session.execute(
            text("SELECT count(*) FROM sbam.email_outbox WHERE idempotency_key='io02-key'")
        ).scalar()
        assert count == 1


def test_io03_concurrent_enqueues_with_the_same_key_leave_exactly_one_row(
    sessions: sessionmaker[Session],
) -> None:
    msg = EmailMessage(
        kind=EmailKind.INVITATION,
        to="io03@example.com",
        subject="hello",
        template="invite",
        context={},
        idempotency_key="io03-key",
    )
    barrier = threading.Barrier(4)
    outcomes: list[str] = []
    lock = threading.Lock()

    def go() -> None:
        barrier.wait(timeout=10)
        try:
            with sessions() as session:
                ctx = TenantContext(A)
                enqueue(EmailOutboxRepository(session, ctx), msg)
                session.commit()
            with lock:
                outcomes.append("ok")
        except IntegrityError:
            with lock:
                outcomes.append("lost")  # the unique index caught a genuine race; caller retries

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert len(outcomes) == 4 and "ok" in outcomes
    with sessions() as session:
        count = session.execute(
            text("SELECT count(*) FROM sbam.email_outbox WHERE idempotency_key='io03-key'")
        ).scalar()
        assert count == 1


def test_ns01_send_writes_one_notification(sessions: sessionmaker[Session]) -> None:
    oid = _outbox_row(sessions, "ns01")
    InAppSink(sessions).send(_item(oid))
    assert _notifications_count(sessions) == 1


def test_ns02_sending_the_same_outbox_id_twice_writes_nothing_more(
    sessions: sessionmaker[Session],
) -> None:
    oid = _outbox_row(sessions, "ns02")
    item = _item(oid)
    InAppSink(sessions).send(item)
    InAppSink(sessions).send(item)
    assert _notifications_count(sessions) == 1


def test_ns03_concurrent_sends_of_the_same_outbox_id_write_one_notification(
    sessions: sessionmaker[Session],
) -> None:
    oid = _outbox_row(sessions, "ns03")
    item = _item(oid)
    barrier = threading.Barrier(4)
    errors: list[BaseException] = []

    def go() -> None:
        try:
            barrier.wait(timeout=10)
            InAppSink(sessions).send(item)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors, errors
    assert _notifications_count(sessions) == 1  # on_conflict_do_nothing: exactly one survives
