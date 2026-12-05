"""Real joined coordinator/inbox composition; authority is the existing synthetic fixture."""

import uuid
from collections.abc import Callable, Iterator
from datetime import timedelta

import pytest
from sbam_api.consumer_inbox.models import ConsumerReceipt
from sbam_api.consumer_inbox.repository import (
    ConsumerInbox,
    Delivery,
    InboxResult,
    cleanup_uncertain,
)
from sbam_api.db.base import Base
from sbam_api.identity.session_transactions import Commit, Outcome
from sbam_api.metering.identity import PhysicalEventKey
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable
from test_joined_customer_commands import NOW, World


@pytest.fixture
def joined(monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    world = World(monkeypatch)
    connection = world.session.connection().execution_options(schema_translate_map={"sbam": None})
    # SQLite fixture deliberately does not enforce tenant FK here; canonical PG tests
    # own that proof. DDL stays in the existing physical root, before business savepoints.
    connection.execute(CreateTable(Base.metadata.tables["sbam.consumer_receipts"]))
    connection.execute(CreateTable(Base.metadata.tables["sbam.consumer_conflicts"]))
    try:
        yield world
    finally:
        world.close()


@pytest.mark.parametrize("late_denial", [False, True])
def test_inbox_joined_real_executor_preserves_effect_receipt_and_security_atomicity(
    joined: World,
    late_denial: bool,
) -> None:
    delivery = Delivery(
        uuid.UUID(int=81),
        PhysicalEventKey(uuid.UUID(int=82), "v1", "source-1"),
        "sha256:" + "c" * 64,
        uuid.UUID(joined.context.tenant_id),
    )

    def effect(session: Session) -> str:
        joined.body(session)
        return "sha256:" + "d" * 64

    def business(session: Session) -> InboxResult:
        result = ConsumerInbox(session).consume(delivery, effect)
        if late_denial:
            joined.now = NOW + timedelta(seconds=11)
        return result

    receipt = joined.run(business)
    assert receipt.security.committed == Commit.YES
    with joined.engine.connect().execution_options(
        schema_translate_map={"sbam": None}
    ) as connection:
        count = connection.scalar(select(func.count()).select_from(ConsumerReceipt))
    if late_denial:
        assert receipt.security.outcome == Outcome.DENY
        assert count == 0 and receipt.value is None
        assert joined.stored() == [("audit", "idle_expired"), ("journal", "idle_expired")]
    else:
        assert receipt.security.outcome == Outcome.ALLOW
        assert count == 1 and receipt.value.outcome == "APPLIED"
        assert joined.stored() == [
            ("business", "domain-result"),
            ("audit", "allowed"),
            ("journal", "allowed"),
        ]


@pytest.mark.parametrize("effect_fails", [False, True])
def test_inbox_joined_cleanup_failure_aborts_root_without_private_listener_detail(
    joined: World,
    monkeypatch: pytest.MonkeyPatch,
    effect_fails: bool,
) -> None:
    delivery = Delivery(
        uuid.UUID(int=81),
        PhysicalEventKey(uuid.UUID(int=82), "v1", "source-1"),
        "sha256:" + "c" * 64,
        uuid.UUID(joined.context.tenant_id),
    )
    remove = event.remove
    held = []

    def fail_inbox_remove(
        target: object,
        identifier: str,
        function: Callable[..., object],
    ) -> None:
        if function.__name__ == "refuse_commit":
            held.append((target, identifier, function))
            raise RuntimeError("private-listener-detail")
        remove(target, identifier, function)

    def effect(session: Session) -> str:
        joined.body(session)
        if effect_fails:
            raise ValueError("private-effect-detail")
        return "sha256:" + "d" * 64

    def business(session: Session) -> InboxResult:
        return ConsumerInbox(session).consume(delivery, effect)

    monkeypatch.setattr("sbam_api.consumer_inbox.repository.event.remove", fail_inbox_remove)
    try:
        receipt = joined.run(business)
        assert receipt.security.outcome == Outcome.UNAVAILABLE
        assert receipt.security.committed == Commit.NO and receipt.value is None
        assert "private" not in repr(receipt)
        assert cleanup_uncertain(joined.session)
        assert joined.stored() == []
    finally:
        for target, identifier, function in held:
            remove(target, identifier, function)
