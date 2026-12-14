"""SQLite savepoints with fake authority/mutations: orchestration, not PG auth proof."""

import hashlib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sbam_api.identity.joined_commands import JoinedCustomerCommand
from sbam_api.identity.repositories.central_authority import bound_fingerprint
from sbam_api.identity.repositories.customer_authority import CustomerAuthorityGuard
from sbam_api.identity.repositories.session import GuardedSessionReader
from sbam_api.identity.session_policy import Activity, Binding, Lease, Limits
from sbam_api.identity.session_transactions import (
    Commit,
    CurrentAuthority,
    CustomerContext,
    Journal,
    Outcome,
    RecoveryPermit,
    Request,
    Result,
    SessionSnapshot,
)
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, insert, select
from sqlalchemy.orm import Session

NOW = datetime(2026, 12, 4, tzinfo=UTC)


class World:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.context = CustomerContext(str(uuid4()), str(uuid4()))
        self.binding = Binding(
            "https://idp.example", "subject", "sid", str(uuid4()), "web", self.context.tenant_id, 1
        )
        self.limits = Limits(
            timedelta(seconds=10), timedelta(hours=1), timedelta(minutes=2), timedelta(minutes=2)
        )
        self.original = SessionSnapshot(
            self.context,
            str(uuid4()),
            1,
            1,
            False,
            "deployment",
            1,
            Lease(self.binding, NOW, NOW, NOW, self.limits),
            1,
            NOW,
        )
        self.request = Request("request", self.context, self.binding)
        self.permit = RecoveryPermit(self.context, "deployment", 1, NOW + timedelta(seconds=30))
        self.now = NOW + timedelta(seconds=1)
        self.engine = create_engine("sqlite://")
        metadata = MetaData()
        self.rows = Table(
            "command_fixture",
            metadata,
            Column("id", Integer, primary_key=True),
            Column("kind", String),
            Column("value", String),
        )
        metadata.create_all(self.engine)
        self.session = Session(self.engine)
        # Explicit physical BEGIN avoids sqlite3 legacy SAVEPOINT-before-BEGIN behavior.
        self.session.connection().exec_driver_sql("BEGIN")
        self.authority = Mock(spec=CustomerAuthorityGuard)
        self.authority.current.return_value = CurrentAuthority(
            self.context, self.binding, (self.limits,)
        )
        self.reader = Mock(spec=GuardedSessionReader)
        self.reader.lookup.return_value = None
        self.reader.load.return_value = self.original
        self.body_calls = 0

        def apply(
            original: SessionSnapshot,
            changed: SessionSnapshot,
            journal: Journal,
            *,
            retain_until: datetime,
        ) -> None:
            self.changed = changed
            assert original is self.original
            self.session.execute(
                insert(self.rows).values(kind="journal", value=journal.result.reason)
            )

        monkeypatch.setattr(
            "sbam_api.identity.joined_commands.GuardedSessionMutations",
            lambda *_: SimpleNamespace(apply=apply),
        )
        self.executor = JoinedCustomerCommand(
            self.session,
            self.authority,
            self.reader,
            self.permit,
            clock=lambda: self.now,
            audit=self.audit,
        )

    def audit(self, session: Session, request: Request, result: Result) -> None:
        assert session is self.session and request is self.request
        session.execute(insert(self.rows).values(kind="audit", value=result.reason))

    def body(self, session: Session) -> str:
        self.body_calls += 1
        session.execute(insert(self.rows).values(kind="business", value="domain-result"))
        return "domain-result"

    def run(self, body: Any = None) -> Any:
        return self.executor.execute(
            self.request,
            body or self.body,
            retain_until=NOW + timedelta(days=1),
            command_digest="b" * 64,
        )

    def stored(self) -> list[tuple[str, str]]:
        with self.engine.connect() as connection:
            return [
                (r[0], r[1])
                for r in connection.execute(select(self.rows.c.kind, self.rows.c.value))
            ]

    def close(self) -> None:
        self.session.close()
        self.engine.dispose()


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Any:
    w = World(monkeypatch)
    try:
        yield w
    finally:
        w.close()


def test_business_audit_security_journal_commit_in_one_root(world: World) -> None:
    receipt = world.run()
    assert receipt.security.outcome == Outcome.ALLOW and receipt.security.committed == Commit.YES
    assert receipt.value == "domain-result"
    assert world.stored() == [
        ("business", "domain-result"),
        ("audit", "allowed"),
        ("journal", "allowed"),
    ]


def test_late_expiry_rolls_back_business_savepoint_and_commits_security_denial(
    world: World,
) -> None:
    def delayed(session: Session) -> str:
        value = world.body(session)
        world.now = NOW + timedelta(seconds=11)
        return value

    receipt = world.run(delayed)
    assert receipt.security.outcome == Outcome.DENY
    assert receipt.security.reason == "idle_expired" and receipt.security.committed == Commit.YES
    assert receipt.value is None
    assert world.stored() == [("audit", "idle_expired"), ("journal", "idle_expired")]


def test_initial_denial_never_calls_business(world: World) -> None:
    world.now = NOW + timedelta(seconds=11)
    receipt = world.run()
    assert receipt.security.outcome == Outcome.DENY and world.body_calls == 0
    assert world.stored() == [("audit", "idle_expired"), ("journal", "idle_expired")]


def test_business_error_rolls_back_all_without_leaking_payload(world: World) -> None:
    def fail(session: Session) -> str:
        world.body(session)
        raise RuntimeError("synthetic-private-business-detail")

    receipt = world.run(fail)
    assert (
        receipt.security.outcome == Outcome.UNAVAILABLE and receipt.security.committed == Commit.NO
    )
    assert receipt.value is None and "private" not in repr(receipt)
    assert world.stored() == []


@pytest.mark.parametrize("phase", ["audit", "journal", "final-flush"])
def test_failure_after_business_savepoint_rolls_back_entire_root(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
) -> None:
    if phase == "audit":
        world.executor._audit = Mock(side_effect=RuntimeError("private-audit"))
    elif phase == "journal":
        monkeypatch.setattr(
            "sbam_api.identity.joined_commands.GuardedSessionMutations",
            Mock(side_effect=RuntimeError("private-journal")),
        )
    else:
        original = world.session.flush
        calls = 0

        def late_flush(*args: Any, **kwargs: Any) -> None:
            nonlocal calls
            original(*args, **kwargs)
            calls += 1
            if calls >= 2:
                world.now = world.permit.valid_until

        monkeypatch.setattr(world.session, "flush", late_flush)
    receipt = world.run()
    assert receipt.security.outcome == Outcome.UNAVAILABLE and receipt.value is None
    assert world.stored() == []


def test_replay_does_not_repeat_business(world: World) -> None:
    prior = Result(
        "request",
        Outcome.REPLAY,
        "allowed",
        Commit.YES,
        2,
        NOW + timedelta(seconds=10),
        world.limits,
    )
    world.reader.lookup.return_value = Journal(
        world.context,
        bound_fingerprint(
            world.context.tenant_id,
            world.context.actor_id,
            world.binding.lease_id,
            world.request.operation_id,
            hashlib.sha256(
                ("joined-command-v1:" + world.request.fingerprint + ":" + "b" * 64).encode()
            ).hexdigest(),
        ),
        prior,
    )
    receipt = world.run()
    assert receipt.security.outcome == Outcome.REPLAY and receipt.security.authorizes is False
    assert world.body_calls == 0 and world.stored() == []


def test_same_operation_with_changed_fingerprint_conflicts(world: World) -> None:
    world.reader.lookup.return_value = Journal(
        world.context, "b" * 64, Result("request", Outcome.REPLAY, "unknown_session", Commit.YES)
    )
    receipt = world.run()
    assert receipt.security.outcome == Outcome.CONFLICT
    assert world.body_calls == 0 and world.stored() == []


def test_missing_enrollment_cannot_be_recreated(world: World) -> None:
    world.reader.load.return_value = None
    receipt = world.run()
    assert receipt.security.reason == "unknown_session" and receipt.security.committed == Commit.NO
    assert world.body_calls == 0 and world.stored() == []


def test_commit_failure_is_unknown_not_a_retry_or_success(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(world.session, "commit", Mock(side_effect=RuntimeError("private-commit")))
    receipt = world.run()
    assert receipt.security.committed == Commit.UNKNOWN and receipt.value is None
    assert world.stored() == []


def test_commit_acknowledged_but_expired_receipt_hides_value(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit = world.session.commit

    def delayed_commit() -> None:
        commit()
        world.now = NOW + timedelta(seconds=11)

    monkeypatch.setattr(world.session, "commit", delayed_commit)
    receipt = world.run()
    assert receipt.security.outcome == Outcome.UNAVAILABLE
    assert (
        receipt.security.reason == "post_commit_expired"
        and receipt.security.committed == Commit.YES
    )
    assert receipt.value is None and len(world.stored()) == 3


def test_callback_session_commit_is_refused_before_publication(world: World) -> None:
    def wrong(session: Session) -> str:
        value = world.body(session)
        session.commit()
        return value

    receipt = world.run(wrong)
    assert (
        receipt.security.outcome == Outcome.UNAVAILABLE and receipt.security.committed == Commit.NO
    )
    assert receipt.value is None and world.stored() == []


def test_executor_is_one_use(world: World) -> None:
    assert world.run().security.committed == Commit.YES
    assert world.run().security.outcome == Outcome.UNAVAILABLE
    assert world.body_calls == 1


def test_backward_clock_during_business_rolls_back_all(world: World) -> None:
    def backwards(session: Session) -> str:
        value = world.body(session)
        world.now = NOW
        return value

    receipt = world.run(backwards)
    assert receipt.security.outcome == Outcome.UNAVAILABLE and world.stored() == []


def test_failed_rollback_retains_cleanup_uncertainty(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        world.session, "rollback", Mock(side_effect=RuntimeError("private-cleanup"))
    )
    world.authority.assert_held.side_effect = ValueError("guard refused")
    receipt = world.run()
    assert receipt.cleanup_complete is False and receipt.security.outcome == Outcome.UNAVAILABLE


@pytest.mark.parametrize("digest", ["", "INVALID", "a" * 63, "A" * 64])
def test_unbound_or_invalid_command_intent_refused_before_business(
    world: World, digest: str
) -> None:
    receipt = world.executor.execute(
        world.request, world.body, retain_until=NOW + timedelta(days=1), command_digest=digest
    )
    assert receipt.security.outcome == Outcome.UNAVAILABLE
    assert world.body_calls == 0 and world.stored() == []


def test_replay_identity_includes_the_business_command_digest(world: World) -> None:
    first = world.run()
    assert first.security.committed == Commit.YES
    with world.engine.connect() as connection:
        assert (
            connection.scalar(select(world.rows.c.value).where(world.rows.c.kind == "journal"))
            == "allowed"
        )
    # The stored journal identity is a versioned hash of BOTH session request and
    # canonical domain intent; the same auth operation alone is insufficient.
    world.reader.lookup.return_value = Journal(
        world.context,
        hashlib.sha256(
            ("joined-command-v1:" + world.request.fingerprint + ":" + "a" * 64).encode()
        ).hexdigest(),
        Result(
            "request",
            Outcome.REPLAY,
            "allowed",
            Commit.YES,
            2,
            NOW + timedelta(seconds=10),
            world.limits,
        ),
    )
    world.session.connection().exec_driver_sql("BEGIN")
    executor = JoinedCustomerCommand(
        world.session,
        world.authority,
        world.reader,
        world.permit,
        clock=lambda: world.now,
        audit=world.audit,
    )
    receipt = executor.execute(
        world.request, world.body, retain_until=NOW + timedelta(days=1), command_digest="b" * 64
    )
    assert receipt.security.outcome == Outcome.CONFLICT and world.body_calls == 1


def test_business_wait_does_not_advance_captured_human_activity(world: World) -> None:
    world.request = replace(world.request, activity=Activity.HUMAN_COMMAND)

    def delayed(session: Session) -> str:
        value = world.body(session)
        world.now = NOW + timedelta(seconds=5)
        return value

    receipt = world.run(delayed)
    assert receipt.security.outcome == Outcome.ALLOW
    assert world.changed.lease.last_activity_at == NOW + timedelta(seconds=1)
    assert receipt.security.expires_at == NOW + timedelta(seconds=11)


def test_refused_executor_preserves_prior_cleanup_uncertainty(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        world.session, "rollback", Mock(side_effect=RuntimeError("private-cleanup"))
    )
    world.authority.assert_held.side_effect = ValueError("guard refused")
    assert world.run().cleanup_complete is False
    assert world.run().cleanup_complete is False


def test_original_foreign_binding_never_reaches_business(world: World) -> None:
    world.reader.load.return_value = replace(
        world.original,
        lease=replace(world.original.lease, binding=replace(world.binding, client_id="other")),
    )
    receipt = world.run()
    assert receipt.security.outcome == Outcome.UNAVAILABLE and world.body_calls == 0


def test_replay_requires_committed_historical_reader_result(world: World) -> None:
    world.reader.lookup.return_value = Journal(
        world.context,
        "a" * 64,
        Result(
            "request",
            Outcome.ALLOW,
            "allowed",
            Commit.NO,
            1,
            NOW + timedelta(seconds=10),
            world.limits,
        ),
    )
    receipt = world.run()
    assert receipt.security.outcome == Outcome.UNAVAILABLE and world.body_calls == 0


def test_audit_callback_cannot_commit_business_before_journal(world: World) -> None:
    def wrong(session: Session, request: Request, result: Result) -> None:
        world.audit(session, request, result)
        session.commit()

    world.executor._audit = wrong
    receipt = world.run()
    assert receipt.security.outcome == Outcome.UNAVAILABLE
    assert receipt.security.committed == Commit.NO and world.stored() == []


def test_temporary_commit_guard_removed_after_command(world: World) -> None:
    from sqlalchemy import event

    assert world.run().security.committed == Commit.YES
    assert not event.contains(world.session, "before_commit", world.executor._before_commit)
    world.session.connection().exec_driver_sql("BEGIN")
    world.session.commit()  # The caller/provider is not permanently patched.


def test_underlying_connection_commit_is_detected_as_unknown(world: World) -> None:
    def unsupported(session: Session) -> str:
        value = world.body(session)
        session.connection().commit()  # Explicitly outside supported callback contract.
        return value

    from sqlalchemy.exc import SAWarning

    with pytest.warns(SAWarning, match="deassociated"):
        receipt = world.run(unsupported)
    assert receipt.security.outcome == Outcome.UNAVAILABLE
    assert receipt.security.committed == Commit.UNKNOWN and receipt.value is None


def test_commit_guard_install_failure_is_redacted_and_reports_uncertainty(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "sbam_api.identity.joined_commands.event.listen",
        Mock(side_effect=RuntimeError("private-listener-error")),
    )
    receipt = world.run()
    assert receipt.security.outcome == Outcome.UNAVAILABLE and receipt.cleanup_complete is False
    assert "private" not in repr(receipt) and world.body_calls == 0


def test_commit_guard_remove_failure_withholds_acknowledged_result(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import event

    remove = event.remove
    monkeypatch.setattr(
        "sbam_api.identity.joined_commands.event.remove",
        Mock(side_effect=RuntimeError("private-detach-error")),
    )
    receipt = world.run()
    assert receipt.security.outcome == Outcome.UNAVAILABLE and receipt.cleanup_complete is False
    assert receipt.security.committed == Commit.YES and receipt.value is None
    # Test owns this exact callback; undo only its synthetic teardown fault.
    remove(world.session, "before_commit", world.executor._before_commit)


def test_keyboard_cancellation_rolls_back_and_preserves_exception(world: World) -> None:
    from sqlalchemy import event

    cancelled = KeyboardInterrupt()

    def interrupted(session: Session) -> str:
        world.body(session)
        raise cancelled

    with pytest.raises(KeyboardInterrupt) as caught:
        world.run(interrupted)
    assert caught.value is cancelled and world.stored() == []
    assert not event.contains(world.session, "before_commit", world.executor._before_commit)
