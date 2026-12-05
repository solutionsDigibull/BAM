import uuid
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from sbam_api.consumer_inbox.models import ConsumerConflict, ConsumerReceipt
from sbam_api.consumer_inbox.repository import (
    ConsumerInbox,
    Delivery,
    InboxCleanupError,
    InboxCommitUnknownError,
    InboxError,
    cleanup_uncertain,
)
from sbam_api.db.base import Base
from sbam_api.db.session import make_engine
from sbam_api.identity.models import Tenant
from sbam_api.metering.identity import PhysicalEventKey
from sqlalchemy import Engine, event, func, select, text
from sqlalchemy.orm import Session

A, B, CONSUMER, PRODUCER = (uuid.UUID(int=i) for i in (11, 12, 13, 14))
DELIVERY = Delivery(
    CONSUMER, PhysicalEventKey(PRODUCER, "source-v1", "event-1"), "sha256:" + "a" * 64, A
)
EFFECT = "sha256:" + "b" * 64


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Engine]:
    engine = make_engine("sqlite:///" + str(tmp_path / "inbox.db")).execution_options(
        schema_translate_map={"sbam": None}
    )

    @event.listens_for(engine, "connect")
    def foreign_keys(connection: object, _record: object) -> None:
        connection.execute("PRAGMA foreign_keys=ON")  # type: ignore[attr-defined]
        # Explicit real BEGIN is necessary for SQLite SAVEPOINT rollback fidelity.
        connection.isolation_level = None  # type: ignore[attr-defined]

    @event.listens_for(engine, "begin")
    def begin(connection: object) -> None:
        connection.exec_driver_sql("BEGIN")  # type: ignore[attr-defined]

    Base.metadata.create_all(
        engine,
        tables=[
            Base.metadata.tables["sbam." + name]
            for name in ("tenants", "consumer_receipts", "consumer_conflicts")
        ],
    )
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE effects (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
        )
    with Session(engine) as session, session.begin():
        session.add_all([Tenant(id=t, name=str(t), status="ACTIVE", row_version=1) for t in (A, B)])
    yield engine
    engine.dispose()


def effect(session: Session) -> str:
    session.execute(text("INSERT INTO effects(value) VALUES ('one')"))
    return EFFECT


def counts(db: Engine) -> tuple[int, int, int]:
    with Session(db) as session:
        return (
            session.scalar(select(func.count()).select_from(ConsumerReceipt)) or 0,
            session.scalar(select(func.count()).select_from(ConsumerConflict)) or 0,
            session.scalar(text("SELECT COUNT(*) FROM effects")) or 0,
        )


def test_inbox_t01_effect_receipt_commit_and_exact_replay(db: Engine) -> None:
    with Session(db) as session, session.begin():
        first = ConsumerInbox(session).consume(DELIVERY, effect)
        assert first.outcome == "APPLIED"
    with Session(db) as session, session.begin():
        replay = ConsumerInbox(session).consume(DELIVERY, lambda _s: pytest.fail("replayed effect"))
        assert replay.outcome == "REPLAY"
        assert replay.receipt_id == first.receipt_id
        assert replay.effect_sha256 == EFFECT
    assert counts(db) == (1, 0, 1)


def test_inbox_t02_caller_rollback_removes_effect_and_receipt(db: Engine) -> None:
    with Session(db) as session:
        session.begin()
        ConsumerInbox(session).consume(DELIVERY, effect)
        session.rollback()
    assert counts(db) == (0, 0, 0)
    with Session(db) as session, session.begin():
        assert ConsumerInbox(session).consume(DELIVERY, effect).outcome == "APPLIED"
    assert counts(db) == (1, 0, 1)


def test_inbox_t03_callback_failure_rolls_back_savepoint_and_caller_may_commit_other_work(
    db: Engine,
) -> None:
    def fail(session: Session) -> str:
        effect(session)
        raise ValueError("synthetic failure")

    with Session(db) as session, session.begin():
        with pytest.raises(ValueError, match="synthetic"):
            ConsumerInbox(session).consume(DELIVERY, fail)
        session.execute(text("INSERT INTO effects(value) VALUES ('unrelated')"))
    assert counts(db) == (0, 0, 1)


@pytest.mark.parametrize(
    "changed",
    [replace(DELIVERY, tenant_id=B), replace(DELIVERY, source_fingerprint="sha256:" + "c" * 64)],
)
def test_inbox_t04_changed_attribution_or_payload_quarantines_without_second_effect(
    db: Engine, changed: Delivery
) -> None:
    with Session(db) as session, session.begin():
        ConsumerInbox(session).consume(DELIVERY, effect)
    ids = []
    for _ in range(2):
        with Session(db) as session, session.begin():
            result = ConsumerInbox(session).consume(
                changed, lambda _s: pytest.fail("conflicting effect")
            )
            assert result.outcome == "QUARANTINED"
            ids.append(result.conflict_id)
    assert ids[0] == ids[1]
    assert counts(db) == (1, 1, 1)


def test_inbox_t05_consumer_identity_and_physical_revision_are_separate_namespaces(
    db: Engine,
) -> None:
    commands = (
        DELIVERY,
        replace(DELIVERY, consumer_id=uuid.UUID(int=31)),
        replace(DELIVERY, source=replace(DELIVERY.source, revision=1)),
    )
    for command in commands:
        with Session(db) as session, session.begin():
            assert ConsumerInbox(session).consume(command, effect).outcome == "APPLIED"
    assert counts(db) == (3, 0, 3)


def test_inbox_t06_invalid_result_rolls_back_whole_effect(db: Engine) -> None:
    def bad(session: Session) -> str:
        effect(session)
        return "not-canonical"

    with Session(db) as session, session.begin():
        with pytest.raises(InboxError, match="digest"):
            ConsumerInbox(session).consume(DELIVERY, bad)
    assert counts(db) == (0, 0, 0)


def test_inbox_t07_callback_commit_refused_before_publication_and_listener_removed(
    db: Engine,
) -> None:
    def bad(session: Session) -> str:
        effect(session)
        session.commit()
        return EFFECT

    with Session(db) as session, session.begin():
        with pytest.raises(InboxError, match="cannot own"):
            ConsumerInbox(session).consume(DELIVERY, bad)
        assert ConsumerInbox(session).consume(DELIVERY, effect).outcome == "APPLIED"
    assert counts(db) == (1, 0, 1)


def test_inbox_t08_no_root_or_dirty_state_refused(db: Engine) -> None:
    with Session(db) as session:
        with pytest.raises(InboxError, match="caller-owned"):
            ConsumerInbox(session).consume(DELIVERY, effect)
        with session.begin():
            session.add(
                Tenant(id=uuid.UUID(int=99), name="unflushed", status="ACTIVE", row_version=1)
            )
            with pytest.raises(InboxError, match="flush staged"):
                ConsumerInbox(session).consume(DELIVERY, effect)
            session.rollback()
    assert counts(db) == (0, 0, 0)


def test_inbox_t09_tenant_parent_restrict_and_no_orphan_adoption(db: Engine) -> None:
    from sqlalchemy.exc import IntegrityError

    with Session(db) as session, session.begin():
        with pytest.raises(IntegrityError):
            ConsumerInbox(session).consume(replace(DELIVERY, tenant_id=uuid.UUID(int=999)), effect)
    assert counts(db) == (0, 0, 0)


@pytest.mark.parametrize("fingerprint", ["", "a" * 64, "sha256:" + "A" * 64, "sha256:" + "a" * 65])
def test_inbox_t10_exact_fingerprint_validation(fingerprint: str) -> None:
    with pytest.raises(InboxError):
        replace(DELIVERY, source_fingerprint=fingerprint)


def test_inbox_t11_lowlevel_callback_commit_is_unknown_not_safe_retry(db: Engine) -> None:
    def escaped(session: Session) -> str:
        effect(session)
        session.connection().commit()
        return EFFECT

    with Session(db) as session:
        session.begin()
        with pytest.raises(InboxCommitUnknownError, match="ownership lost"):
            ConsumerInbox(session).consume(DELIVERY, escaped)
        session.rollback()
    # SQLite has no deferred completion trigger. This explicitly demonstrates why
    # bypassing transaction ownership is unsupported and must never be ACKed/retried.
    assert counts(db) == (1, 0, 1)


def test_inbox_t12_migration_is_single_allocated_head_and_metadata_has_tenant_roots() -> None:
    from alembic.script import ScriptDirectory
    from sbam_api.db.migrate import config

    graph = ScriptDirectory.from_config(config())
    assert len(graph.get_heads()) == 1
    assert "0093_accounting_inbox" in {item.revision for item in graph.walk_revisions()}
    revision = graph.get_revision("0093_accounting_inbox")
    assert revision is not None and revision.down_revision == "0092_user_sessions"
    for model in (ConsumerReceipt, ConsumerConflict):
        tenant = model.__table__.columns.tenant_id
        assert not tenant.nullable
        assert [(fk.target_fullname, fk.ondelete) for fk in tenant.foreign_keys] == [
            ("tenants.id", "RESTRICT")
        ]


def test_inbox_t13_joined_business_savepoint_can_roll_back_receipt_with_effect(db: Engine) -> None:
    with Session(db) as session, session.begin():
        # Mirrors the real joined executor's root ownership guard. Savepoint release
        # is legitimate; callback Session.commit still must never commit the root.
        def joined_guard(current: Session) -> None:
            if not current.in_nested_transaction():
                raise InboxError("joined executor owns root commit")

        event.listen(session, "before_commit", joined_guard)
        try:
            with pytest.raises(ValueError, match="late denial"), session.begin_nested():
                ConsumerInbox(session).consume(DELIVERY, effect)
                raise ValueError("late denial")
            assert session.scalar(select(func.count()).select_from(ConsumerReceipt)) == 0
            assert session.scalar(text("SELECT COUNT(*) FROM effects")) == 0
            # The outer root remains available for committed security-only denial.
            session.execute(text("INSERT INTO effects(value) VALUES ('security-only')"))
        finally:
            event.remove(session, "before_commit", joined_guard)
    assert counts(db) == (0, 0, 1)


def test_inbox_t14_callback_cannot_release_owned_savepoint(db: Engine) -> None:
    def escaped(session: Session) -> str:
        effect(session)
        savepoint = session.get_nested_transaction()
        assert savepoint is not None
        savepoint.commit()
        return EFFECT

    with Session(db) as session, session.begin():
        with pytest.raises(InboxError, match="cannot own"):
            ConsumerInbox(session).consume(DELIVERY, escaped)
    assert counts(db) == (0, 0, 0)


@pytest.mark.parametrize("primary", [ValueError("effect failed"), KeyboardInterrupt("cancelled")])
def test_inbox_t15_listener_removal_failure_preserves_primary_and_poison_state(
    db: Engine,
    monkeypatch: pytest.MonkeyPatch,
    primary: BaseException,
) -> None:
    remove = event.remove
    held = []

    def fail_remove(target: object, identifier: str, function: Callable[..., object]) -> None:
        held.append((target, identifier, function))
        raise RuntimeError("private-listener-detail")

    def fail_effect(session: Session) -> str:
        effect(session)
        raise primary

    monkeypatch.setattr("sbam_api.consumer_inbox.repository.event.remove", fail_remove)
    with Session(db) as session:
        session.begin()
        try:
            with pytest.raises(type(primary)) as caught:
                ConsumerInbox(session).consume(DELIVERY, fail_effect)
            assert caught.value is primary
            assert cleanup_uncertain(session)
            assert "private-listener" not in repr(primary.__notes__)
            assert any("discard session" in note for note in primary.__notes__)
            with pytest.raises(InboxCleanupError) as refusal:
                ConsumerInbox(session).consume(DELIVERY, effect)
            assert refusal.value.cleanup_uncertain and refusal.value.rollback_required
        finally:
            for target, identifier, function in held:
                remove(target, identifier, function)
            session.rollback()
    assert counts(db) == (0, 0, 0)


def test_inbox_t16_listener_removal_failure_without_primary_is_fixed_cleanup_error(
    db: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    remove = event.remove
    held = []

    def fail_remove(target: object, identifier: str, function: Callable[..., object]) -> None:
        held.append((target, identifier, function))
        raise RuntimeError("private-listener-detail")

    monkeypatch.setattr("sbam_api.consumer_inbox.repository.event.remove", fail_remove)
    with Session(db) as session:
        session.begin()
        try:
            with pytest.raises(InboxCleanupError) as caught:
                ConsumerInbox(session).consume(DELIVERY, effect)
            assert caught.value.rollback_required and caught.value.cleanup_uncertain
            assert "private-listener" not in str(caught.value)
            assert caught.value.__context__ is None
            assert cleanup_uncertain(session)
        finally:
            for target, identifier, function in held:
                remove(target, identifier, function)
            session.rollback()
    assert counts(db) == (0, 0, 0)


@pytest.mark.parametrize("partially_installed", [False, True])
def test_inbox_t17_registration_failure_is_redacted_and_never_runs_effect(
    db: Engine,
    monkeypatch: pytest.MonkeyPatch,
    partially_installed: bool,
) -> None:
    listen = event.listen

    def fail_listen(target: object, identifier: str, function: Callable[..., object]) -> None:
        if partially_installed:
            listen(target, identifier, function)
        raise RuntimeError("private-install-detail")

    monkeypatch.setattr("sbam_api.consumer_inbox.repository.event.listen", fail_listen)
    with Session(db) as session:
        session.begin()
        with pytest.raises(InboxCleanupError) as caught:
            ConsumerInbox(session).consume(DELIVERY, lambda _s: pytest.fail("effect invoked"))
        assert "private-install" not in str(caught.value)
        assert caught.value.__context__ is None and cleanup_uncertain(session)
        session.rollback()
    assert counts(db) == (0, 0, 0)
