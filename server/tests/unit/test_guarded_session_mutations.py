"""Synthetic SQL execution/rollback responsibility; not actual PG atomicity acceptance."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import cast
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sbam_api.identity.repositories.session import GuardedSessionReader
from sbam_api.identity.repositories.session_mutations import (
    GuardedSessionMutations,
    SessionMutationUnavailableError,
)
from sbam_api.identity.session_policy import Binding, Lease, SessionRole, defaults
from sbam_api.identity.session_transactions import (
    Coordinator,
    CurrentAuthority,
    CustomerContext,
    Journal,
    RecoveryPermit,
    Request,
    SessionSnapshot,
)
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

NOW = datetime(2026, 12, 4, tzinfo=UTC)


class World:
    def __init__(self) -> None:
        self.context = CustomerContext(str(uuid4()), str(uuid4()))
        binding = Binding(
            "https://idp.example", "subject", "sid", str(uuid4()), "web", self.context.tenant_id, 1
        )
        limits = defaults(SessionRole.FDE)
        self.original = SessionSnapshot(
            self.context,
            str(uuid4()),
            1,
            1,
            False,
            "deployment",
            1,
            Lease(binding, NOW, NOW, NOW, limits),
            1,
            NOW,
        )
        permit = RecoveryPermit(self.context, "deployment", 1, NOW + timedelta(seconds=60))
        self.changed, result = Coordinator._decide(
            Request("request", self.context, binding),
            self.original,
            CurrentAuthority(self.context, binding, (limits,)),
            permit,
            NOW + timedelta(seconds=1),
        )
        assert self.changed is not None
        self.journal = Journal(self.context, "a" * 64, result)
        self.retain_until = NOW + timedelta(days=1)
        self.mock = Mock(spec=Session)
        cursor = Mock(spec=CursorResult)
        cursor.rowcount = 1
        self.mock.execute.return_value = cursor
        self.reader = Mock(spec=GuardedSessionReader)
        self.writer = GuardedSessionMutations(cast(Session, self.mock), self.context, self.reader)

    def apply(self) -> None:
        assert self.changed is not None
        self.writer.apply(self.original, self.changed, self.journal, retain_until=self.retain_until)


def test_single_root_conditional_update_and_journal_insert_without_commit() -> None:
    w = World()
    w.apply()
    assert w.mock.execute.call_count == 2
    update = w.mock.execute.call_args_list[0].args[0]
    insert = w.mock.execute.call_args_list[1].args[0]
    assert update.table.name == "customer_session_leases"
    assert insert.table.name == "customer_session_operations"
    params = update.compile().params
    assert w.original.lease.binding.client_id in params.values()
    assert w.original.deployment_id in params.values()
    assert str(update).count("tenant_id") >= 1 and str(update).count("actor_id") >= 1
    assert update.get_execution_options()["synchronize_session"] is False
    assert insert.compile().params["result_outcome"] == "allow"
    assert w.reader.assert_loaded.call_count == 3
    w.mock.begin.assert_not_called()
    w.mock.commit.assert_not_called()
    w.mock.rollback.assert_not_called()


def test_writer_refuses_reuse_after_success() -> None:
    w = World()
    w.apply()
    with pytest.raises(SessionMutationUnavailableError, match="already attempted"):
        w.apply()
    assert w.mock.execute.call_count == 2


@pytest.mark.parametrize("rowcount", [0, 2, -1])
def test_conditional_revision_failure_never_inserts_journal_and_is_sticky(rowcount: int) -> None:
    w = World()
    w.mock.execute.return_value.rowcount = rowcount
    with pytest.raises(SessionMutationUnavailableError, match="revision unavailable"):
        w.apply()
    assert w.mock.execute.call_count == 1
    with pytest.raises(SessionMutationUnavailableError, match="already attempted"):
        w.apply()


@pytest.mark.parametrize("phase", ["update", "journal", "flush", "postwait"])
def test_sql_or_guard_failure_preserves_owner_rollback_responsibility(phase: str) -> None:
    w = World()
    error = RuntimeError("synthetic failure")
    if phase == "update":
        w.mock.execute.side_effect = error
    elif phase == "journal":
        w.mock.execute.side_effect = [w.mock.execute.return_value, error]
    elif phase == "flush":
        w.mock.flush.side_effect = error
    else:
        w.reader.assert_loaded.side_effect = [None, error]
    with pytest.raises(RuntimeError) as captured:
        w.apply()
    assert captured.value is error
    w.mock.commit.assert_not_called()
    w.mock.rollback.assert_not_called()
    with pytest.raises(SessionMutationUnavailableError):
        w.apply()


@pytest.mark.parametrize(
    "fault",
    [
        "revision",
        "admission",
        "deployment",
        "binding",
        "caps",
        "retention",
        "fingerprint",
        "journal-context",
        "result-revision",
    ],
)
def test_invalid_or_foreign_staging_refused_before_sql(fault: str) -> None:
    w = World()
    changed = w.changed
    assert changed is not None
    if fault == "revision":
        w.changed = replace(changed, revision=3)
    elif fault == "admission":
        w.changed = replace(changed, admission_id=str(uuid4()))
    elif fault == "deployment":
        w.changed = replace(changed, deployment_id="other")
    elif fault == "binding":
        w.changed = replace(
            changed,
            lease=replace(changed.lease, binding=replace(changed.lease.binding, client_id="other")),
        )
    elif fault == "caps":
        w.changed = replace(
            changed,
            lease=replace(
                changed.lease, limits=replace(changed.lease.limits, idle=timedelta(hours=1))
            ),
        )
    elif fault == "retention":
        w.retain_until = NOW + timedelta(minutes=1)
    elif fault == "fingerprint":
        w.journal = replace(w.journal, fingerprint="invalid")
    elif fault == "journal-context":
        w.journal = replace(w.journal, context=CustomerContext(str(uuid4()), str(uuid4())))
    else:
        w.journal = replace(w.journal, result=replace(w.journal.result, revision=3))
    with pytest.raises(SessionMutationUnavailableError):
        w.apply()
    w.mock.execute.assert_not_called()


def test_expired_original_cannot_be_resurrected_by_a_new_touch() -> None:
    w = World()
    assert w.changed is not None
    touch = NOW + timedelta(hours=1)
    w.changed = replace(
        w.changed, observed_at=touch, lease=replace(w.changed.lease, last_activity_at=touch)
    )
    w.journal = replace(
        w.journal,
        result=replace(
            w.journal.result,
            expires_at=touch + w.changed.lease.limits.idle,
        ),
    )
    with pytest.raises(SessionMutationUnavailableError):
        w.apply()
    w.mock.execute.assert_not_called()


def test_reader_must_prove_original_locked_snapshot_before_writes() -> None:
    w = World()
    w.reader.assert_loaded.side_effect = ValueError("locked snapshot unavailable")
    with pytest.raises(ValueError):
        w.apply()
    w.mock.execute.assert_not_called()


def test_terminal_denial_is_persisted_as_deny_not_allow() -> None:
    w = World()
    permit = RecoveryPermit(w.context, "deployment", 1, NOW + timedelta(hours=2))
    w.changed, result = Coordinator._decide(
        Request("request", w.context, w.original.lease.binding),
        w.original,
        CurrentAuthority(w.context, w.original.lease.binding, (w.original.lease.limits,)),
        permit,
        NOW + timedelta(hours=1),
    )
    w.journal = replace(w.journal, result=result)
    w.apply()
    params = w.mock.execute.call_args_list[1].args[0].compile().params
    assert params["result_outcome"] == "deny"
    assert params["result_reason"] == "idle_expired"


def test_fractional_caps_cannot_be_silently_truncated_in_storage() -> None:
    w = World()
    assert w.changed is not None
    limits = replace(w.changed.lease.limits, idle=timedelta(minutes=29, microseconds=1))
    w.changed = replace(w.changed, lease=replace(w.changed.lease, limits=limits))
    w.journal = replace(
        w.journal,
        result=replace(
            w.journal.result,
            effective_limits=limits,
            expires_at=NOW + limits.idle,
        ),
    )
    with pytest.raises(SessionMutationUnavailableError):
        w.apply()
    w.mock.execute.assert_not_called()
