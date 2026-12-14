"""Mocked root/commit faults; not a PostgreSQL/IdP/browser publication proof."""

import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sbam_api.identity.authentication_commit import AuthenticationCommitOwner
from sbam_api.identity.enrollment import EnrollmentReceipt, EnrollmentStage
from sbam_api.identity.session_transactions import Commit
from sqlalchemy.orm import Session
from test_customer_enrollment import NOW, World


class CommitWorld(World):
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__()
        self.connection = Mock()
        self.connection.closed = False
        self.connection.dialect.name = "postgresql"
        self.connection.get_transaction.return_value = object()
        self.mock.connection.return_value = self.connection
        self.listeners: list[Callable[[Session], None]] = []

        def listen(_: Any, name: str, callback: Callable[[Session], None]) -> None:
            assert name == "before_commit"
            self.listeners.append(callback)

        def remove(_: Any, name: str, callback: Callable[[Session], None]) -> None:
            assert name == "before_commit"
            self.listeners.remove(callback)

        monkeypatch.setattr("sbam_api.identity.authentication_commit.event.listen", listen)
        monkeypatch.setattr("sbam_api.identity.authentication_commit.event.remove", remove)
        self.mock.commit.side_effect = lambda: [
            cb(cast(Session, self.mock)) for cb in self.listeners
        ]
        self.receipt = EnrollmentReceipt(
            EnrollmentStage.STAGED,
            uuid4(),
            UUID(self.proof.binding.lease_id),
            NOW + timedelta(minutes=10),
        )

    def owner(self) -> AuthenticationCommitOwner:
        return AuthenticationCommitOwner(
            cast(Session, self.mock),
            self.proof,
            self.authority,
            self.permit,
            clock=lambda: self.now,
        )


def test_publication_acknowledges_only_fresh_owned_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    w = CommitWorld(monkeypatch)
    result = w.owner().execute(lambda _: w.receipt)
    assert result.published and result.committed == Commit.YES and result.staged == w.receipt
    assert not w.listeners
    assert w.mock.flush.call_count == 2
    w.mock.commit.assert_called_once()
    w.mock.rollback.assert_not_called()


def test_publication_replay_is_rolled_back_and_never_published(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = CommitWorld(monkeypatch)
    result = w.owner().execute(lambda _: replace(w.receipt, stage=EnrollmentStage.REPLAY))
    assert result.committed == Commit.NO and not result.published
    w.mock.commit.assert_not_called()
    w.mock.rollback.assert_called_once()


def test_publication_callback_cannot_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    w = CommitWorld(monkeypatch)

    def bad(session: Session) -> EnrollmentReceipt:
        session.commit()
        return w.receipt

    result = w.owner().execute(bad)
    assert result.committed == Commit.NO and not result.published
    w.mock.rollback.assert_called_once()
    assert not w.listeners


@pytest.mark.parametrize("fault", ["expired", "clock", "recovery", "dirty", "lease", "receipt"])
def test_publication_refuses_invalid_stage_or_fence(
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    w = CommitWorld(monkeypatch)
    owner = w.owner()

    def stage(_: Session) -> EnrollmentReceipt:
        if fault == "expired":
            w.now = w.proof.valid_until
        elif fault == "clock":
            w.now -= timedelta(seconds=1)
        elif fault == "recovery":
            w.authority.assert_recovery.side_effect = RuntimeError("synthetic private fence")
        elif fault == "lease":
            return replace(w.receipt, lease_id=uuid4())
        elif fault == "receipt":
            return cast(EnrollmentReceipt, object())
        return w.receipt

    if fault == "dirty":
        w.mock.dirty = (object(),)
    result = owner.execute(stage)
    assert result.committed == Commit.NO and not result.published
    w.mock.commit.assert_not_called()
    assert not w.listeners


@pytest.mark.parametrize("during", ["flush", "commit-listener"])
def test_publication_expiry_during_final_blocking_work_refuses_commit(
    monkeypatch: pytest.MonkeyPatch,
    during: str,
) -> None:
    w = CommitWorld(monkeypatch)
    flushes = 0

    def flush() -> None:
        nonlocal flushes
        flushes += 1
        if flushes == (1 if during == "flush" else 2):
            w.now = w.proof.valid_until

    w.mock.flush.side_effect = flush
    result = w.owner().execute(lambda _: w.receipt)
    # Invoking commit may fail in a listener before the driver call. Conservatively
    # classify as UNKNOWN: never infer a commit acknowledgement from an exception.
    assert result.committed == (Commit.NO if during == "flush" else Commit.UNKNOWN)
    assert not result.published and result.staged is None
    w.mock.rollback.assert_called_once()


def test_publication_commit_transport_failure_is_unknown_without_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = CommitWorld(monkeypatch)
    w.mock.commit.side_effect = OSError("synthetic private driver detail")
    owner = w.owner()
    result = owner.execute(lambda _: w.receipt)
    assert result.committed == Commit.UNKNOWN and not result.published
    assert owner.execute(lambda _: pytest.fail("must not retry")).committed == Commit.NO
    w.mock.commit.assert_called_once()


def test_publication_lost_low_level_root_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    w = CommitWorld(monkeypatch)

    def stage(_: Session) -> EnrollmentReceipt:
        w.connection.get_transaction.return_value = object()
        return w.receipt

    result = w.owner().execute(stage)
    assert result.committed == Commit.UNKNOWN and not result.published
    w.mock.commit.assert_not_called()


def test_publication_postcommit_expiry_acknowledges_but_withholds_publication(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = CommitWorld(monkeypatch)
    commit = w.mock.commit.side_effect

    def delayed() -> None:
        commit()
        w.now = w.proof.valid_until

    w.mock.commit.side_effect = delayed
    result = w.owner().execute(lambda _: w.receipt)
    assert result.committed == Commit.YES and not result.published and result.staged is None


@pytest.mark.parametrize("fault", ["rollback", "listener"])
def test_publication_cleanup_uncertainty_withholds_stage(
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
) -> None:
    w = CommitWorld(monkeypatch)
    if fault == "rollback":
        w.mock.rollback.side_effect = RuntimeError("private rollback detail")
        w.receipt = replace(w.receipt, stage=EnrollmentStage.REPLAY)
    else:
        monkeypatch.setattr(
            "sbam_api.identity.authentication_commit.event.remove",
            Mock(side_effect=RuntimeError("private remove detail")),
        )
    result = w.owner().execute(lambda _: w.receipt)
    assert not result.cleanup_complete and not result.published and result.staged is None


def test_publication_cancellation_preserves_primary_and_rolls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = CommitWorld(monkeypatch)
    original = asyncio.CancelledError()

    def cancel(_: Session) -> EnrollmentReceipt:
        raise original

    with pytest.raises(asyncio.CancelledError) as caught:
        w.owner().execute(cancel)
    assert caught.value is original and not w.listeners
    w.mock.rollback.assert_called_once()
