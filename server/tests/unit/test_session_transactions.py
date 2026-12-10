"""Transactional fake conformance for internal coordinator; not SQL/durability proof."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sbam_api.identity.session_policy import Activity, Binding, Lease, SessionRole, defaults
from sbam_api.identity.session_transactions import (
    COMMITTED_DENIAL_REASONS,
    TERMINAL_REASONS,
    Commit,
    Coordinator,
    CurrentAuthority,
    CustomerContext,
    Journal,
    Operation,
    Outcome,
    RecoveryPermit,
    Request,
    Result,
    SessionSnapshot,
)

START = datetime(2026, 12, 4, tzinfo=UTC)
CONTEXT = CustomerContext("actor", "tenant")
BINDING = Binding("https://idp.example/realm", "subject", "sid", "lease", "sbam-fde", "tenant", 1)
FDE, ADMIN = defaults(SessionRole.FDE), defaults(SessionRole.ADMIN)
STATE = SessionSnapshot(
    CONTEXT,
    "admission",
    1,
    1,
    False,
    "control",
    1,
    Lease(BINDING, START, START, START, FDE),
    1,
    START,
)


class World:
    def __init__(self) -> None:
        self.instant = START + timedelta(minutes=9)
        self.state: SessionSnapshot | None = STATE
        self.authority: CurrentAuthority | None = CurrentAuthority(CONTEXT, BINDING, (FDE,))
        self.journals: dict[str, Journal] = {}
        self.flushes, self.commits, self.opens, self.fences = 0, 0, 0, 0
        self.active = False
        self.delay_load = timedelta(0)
        self.delay_flush: list[timedelta] = []
        self.delay_commit = timedelta(0)
        self.after_flush: Any = None
        self.bad_commit = False
        self.commit_ack_lost = False
        self.fail_cleanup = False
        self.suppress_failure = False
        self.fence_unavailable = False
        self.permit_generation = 1
        self.permit_seconds = 60
        self.candidate: SessionSnapshot | None = None
        self.pending: Journal | None = None
        self.service = Coordinator(self.transaction, self.fence, lambda: self.instant)

    def fence(self, context: CustomerContext) -> RecoveryPermit:
        assert not self.active  # no network/provider I/O under SQL locks
        self.fences += 1
        if self.fence_unavailable:
            raise OSError("private-provider-error")
        return RecoveryPermit(
            context,
            "control",
            self.permit_generation,
            self.instant + timedelta(seconds=self.permit_seconds),
        )

    @contextmanager
    def transaction(self, context: CustomerContext) -> Any:
        self.opens += 1
        self.active = True
        self.candidate, self.pending = self.state, None
        try:
            yield self
        except Exception:
            if not self.suppress_failure:
                raise
        finally:
            self.active = False
            self.candidate, self.pending = None, None
        if self.fail_cleanup:
            raise OSError("private-close-error")

    def lookup(self, operation_id: str) -> Journal | None:
        return self.journals.get(operation_id)

    def load(self, binding: Binding) -> SessionSnapshot | None:
        self.instant += self.delay_load
        return self.state

    def current_authority(self, state: SessionSnapshot) -> CurrentAuthority | None:
        assert self.active
        return self.authority

    def save(self, state: SessionSnapshot) -> None:
        self.candidate = state

    def record(self, journal: Journal) -> None:
        self.pending = journal

    def flush(self) -> None:
        self.flushes += 1
        if self.delay_flush:
            self.instant += self.delay_flush.pop(0)
        if self.after_flush is not None:
            self.after_flush(self)

    def commit(self) -> None:
        if self.bad_commit:
            raise OSError("private-commit-error")
        self.state = self.candidate
        assert self.pending is not None
        self.journals[self.pending.result.operation_id] = self.pending
        self.commits += 1
        self.instant += self.delay_commit
        if self.commit_ack_lost:
            raise OSError("private-commit-ack-error")


def request(operation_id: str = "request", **kwargs: Any) -> Request:
    return Request(operation_id, CONTEXT, BINDING, **kwargs)


def test_session_tx_access_commits_before_allowed_result() -> None:
    world = World()
    result = world.service.execute(request())
    assert result.authorizes and result.committed == Commit.YES
    assert world.commits == 1 and not world.active
    assert world.state is not None and world.state.lease.last_activity_at == START


def test_session_tx_expiry_during_load_cannot_be_touched() -> None:
    world = World()
    world.instant = START + timedelta(minutes=29)
    world.delay_load = timedelta(seconds=61)
    result = world.service.execute(request(activity=Activity.HUMAN_COMMAND))
    # The external permit expires too: no authoritative allow or SQL commit.
    assert result.outcome == Outcome.UNAVAILABLE and world.commits == 0
    assert world.state == STATE


def test_session_tx_expiry_while_waiting_but_permit_valid_commits_terminal() -> None:
    world = World()
    world.instant = START + timedelta(minutes=29, seconds=50)
    world.delay_load = timedelta(seconds=11)
    result = world.service.execute(request(activity=Activity.HUMAN_COMMAND))
    assert result.outcome == Outcome.DENY and result.reason == "idle_expired"
    assert result.committed == Commit.YES and world.commits == 1
    assert world.state is not None and world.state.lease.last_activity_at == START
    assert world.state.lease.revoked


def test_session_tx_blocking_flush_cannot_resurrect_from_tentative_touch() -> None:
    world = World()
    world.instant = START + timedelta(minutes=29, seconds=50)
    world.delay_flush = [timedelta(seconds=11)]
    result = world.service.execute(request(activity=Activity.HUMAN_COMMAND))
    assert result.reason == "idle_expired" and not result.authorizes
    assert world.flushes == 2 and world.commits == 1
    assert world.state is not None and world.state.lease.last_activity_at == START
    assert world.state.lease.revoked


def test_session_tx_tightening_survives_background_and_later_looser_policy() -> None:
    world = World()
    world.authority = CurrentAuthority(CONTEXT, BINDING, (ADMIN,))
    assert world.service.execute(request()).authorizes
    assert world.state is not None and world.state.lease.limits == ADMIN
    world.instant = START + timedelta(minutes=10)
    world.authority = CurrentAuthority(CONTEXT, BINDING, (FDE,))
    result = world.service.execute(request("second"))
    assert result.reason == "idle_expired" and result.committed == Commit.YES


@pytest.mark.parametrize(
    "fault,reason",
    [
        ("revoked", "revoked"),
        ("admission", "admission_revoked"),
        ("generation", "generation_superseded"),
        ("recovery", "recovery_changed"),
        ("grant", "binding_changed"),
        ("no_grant", "no_current_grant"),
    ],
)
def test_session_tx_security_denials_are_committed(fault: str, reason: str) -> None:
    world = World()
    if fault == "revoked":
        world.state = replace(STATE, lease=replace(STATE.lease, revoked=True))
    elif fault == "admission":
        world.state = replace(STATE, admission_revoked=True)
    elif fault == "generation":
        world.state = replace(STATE, admission_generation=2)
    elif fault == "recovery":
        world.permit_generation = 2
    elif fault == "grant":
        world.authority = CurrentAuthority(CONTEXT, replace(BINDING, grant_version=2), (FDE,))
    else:
        world.authority = None
    result = world.service.execute(request(activity=Activity.EXPLICIT_CONTINUE))
    assert result.reason == reason and result.committed == Commit.YES and world.commits == 1
    assert not result.authorizes and world.state is not None and world.state.lease.revoked


def test_session_tx_unknown_or_foreign_lease_never_enrolls_or_changes_victim() -> None:
    for state in (
        None,
        replace(STATE, context=CustomerContext("other", "tenant")),
        replace(
            STATE, lease=replace(STATE.lease, binding=replace(BINDING, client_id="sbam-admin"))
        ),
    ):
        world = World()
        world.state = state
        result = world.service.execute(request())
        assert result.reason == "unknown_session" and world.state == state
        assert not result.authorizes


def test_session_tx_replay_or_changed_intent_is_not_fresh_authorization() -> None:
    world = World()
    assert world.service.execute(request()).authorizes
    committed = world.state
    world.instant += timedelta(seconds=1)
    replay = world.service.execute(request())
    assert replay.outcome == Outcome.REPLAY and not replay.authorizes
    conflict = world.service.execute(request(activity=Activity.HUMAN_COMMAND))
    assert conflict.outcome == Outcome.CONFLICT and not conflict.authorizes
    assert conflict.committed == Commit.NO
    assert world.commits == 1 and world.state == committed


@pytest.mark.parametrize("ack_lost", [False, True])
def test_session_tx_commit_failure_is_unknown_never_allowed(ack_lost: bool) -> None:
    world = World()
    world.bad_commit = not ack_lost
    world.commit_ack_lost = ack_lost
    result = world.service.execute(request())
    assert result.outcome == Outcome.UNAVAILABLE and result.committed == Commit.UNKNOWN
    assert not result.authorizes and "private" not in repr(result)
    if ack_lost:
        world.commit_ack_lost = False
        replay = world.service.execute(request())
        assert replay.outcome == Outcome.REPLAY and not replay.authorizes


def test_session_tx_suppressed_commit_error_cannot_become_allow() -> None:
    world = World()
    world.bad_commit = world.suppress_failure = True
    result = world.service.execute(request())
    assert result.outcome == Outcome.UNAVAILABLE and result.committed == Commit.UNKNOWN
    assert not result.authorizes


def test_session_tx_cleanup_failure_preserves_known_commit_without_allow() -> None:
    world = World()
    world.fail_cleanup = True
    result = world.service.execute(request())
    assert result.committed == Commit.YES and result.outcome == Outcome.UNAVAILABLE
    assert not result.authorizes and world.commits == 1


@pytest.mark.parametrize("fault", ["unavailable", "oversized", "expired", "regression"])
def test_session_tx_fence_or_clock_refusal_has_no_commit(fault: str) -> None:
    world = World()
    if fault == "unavailable":
        world.fence_unavailable = True
    elif fault == "oversized":
        world.permit_seconds = 61
    elif fault == "expired":
        world.permit_seconds = 0
    else:
        world.delay_load = timedelta(seconds=-1)
    result = world.service.execute(request())
    assert result.outcome == Outcome.UNAVAILABLE and world.commits == 0 and world.state == STATE


def test_session_tx_absolute_expiry_during_commit_never_returns_allow() -> None:
    world = World()
    world.instant = START + timedelta(hours=11, minutes=59, seconds=50)
    world.state = replace(
        STATE, lease=replace(STATE.lease, last_activity_at=world.instant), observed_at=world.instant
    )
    world.delay_commit = timedelta(seconds=11)
    result = world.service.execute(request())
    assert result.outcome == Outcome.UNAVAILABLE and result.reason == "post_commit_expired"
    assert result.committed == Commit.YES and not result.authorizes


def test_session_tx_selective_revoke_commits_without_revoking_admission() -> None:
    world = World()
    result = world.service.execute(request(operation=Operation.REVOKE_LEASE))
    assert result.reason == "revoked" and result.committed == Commit.YES
    assert world.state is not None and world.state.lease.revoked
    assert not world.state.admission_revoked
    assert world.service.execute(request("next")).reason == "revoked"


def test_session_tx_authority_loss_during_flush_is_reread_and_committed() -> None:
    world = World()

    def revoke(current: World) -> None:
        current.authority = None

    world.after_flush = revoke
    result = world.service.execute(request(activity=Activity.HUMAN_COMMAND))
    assert result.outcome == Outcome.DENY and result.reason == "no_current_grant"
    assert result.committed == Commit.YES and world.state is not None
    assert world.state.lease.revoked and world.state.lease.last_activity_at == START


def test_session_tx_postflush_tightening_does_not_count_wait_as_activity() -> None:
    world = World()
    first = world.instant
    world.delay_flush = [timedelta(seconds=10)]

    def tighten(current: World) -> None:
        current.authority = CurrentAuthority(CONTEXT, BINDING, (ADMIN,))

    world.after_flush = tighten
    result = world.service.execute(request(activity=Activity.HUMAN_COMMAND))
    assert result.authorizes and result.effective_limits == ADMIN
    assert world.state is not None and world.state.lease.last_activity_at == first
    assert result.expires_at == first + ADMIN.idle


def test_session_tx_terminal_denial_is_not_reversed_inside_one_operation() -> None:
    world = World()
    world.authority = None

    def restore(current: World) -> None:
        current.authority = CurrentAuthority(CONTEXT, BINDING, (FDE,))

    world.after_flush = restore
    result = world.service.execute(request())
    assert result.reason == "no_current_grant" and not result.authorizes
    assert world.state is not None and world.state.lease.revoked


def test_session_tx_invalid_terminal_reason_cannot_produce_allow() -> None:
    with pytest.raises(ValueError):
        replace(STATE, lease=replace(STATE.lease, revoked=True), terminal_reason="allowed")


def test_session_tx_postflush_looser_policy_keeps_cumulative_caps() -> None:
    world = World()
    world.authority = CurrentAuthority(CONTEXT, BINDING, (ADMIN,))

    def loosen(current: World) -> None:
        current.authority = CurrentAuthority(CONTEXT, BINDING, (FDE,))

    world.after_flush = loosen
    result = world.service.execute(request())
    assert result.authorizes and result.effective_limits == ADMIN
    assert result.expires_at == START + ADMIN.idle
    assert world.state is not None and world.state.lease.limits == ADMIN


@pytest.mark.parametrize(
    "reason",
    sorted(
        TERMINAL_REASONS
        | {
            "unknown_session",
            "security_state_unavailable",
            "operation_conflict",
            "post_commit_expired",
        }
    ),
)
def test_session_result_denial_reason_cannot_authorize(reason: str) -> None:
    with pytest.raises(ValueError, match="invalid security result"):
        Result("request", Outcome.ALLOW, reason, Commit.YES, 1, START + timedelta(minutes=1), FDE)


@pytest.mark.parametrize(
    "reason", ["allowed", "security_state_unavailable", "operation_conflict", "post_commit_expired"]
)
def test_session_result_uncommitted_reason_cannot_be_persisted_denial(reason: str) -> None:
    with pytest.raises(ValueError, match="invalid security result"):
        Result("request", Outcome.DENY, reason, Commit.YES)


@pytest.mark.parametrize("reason", sorted(COMMITTED_DENIAL_REASONS))
def test_session_result_committed_denial_remains_non_authorizing_on_replay(reason: str) -> None:
    result = Result("request", Outcome.DENY, reason, Commit.YES)
    assert not result.authorizes and not replace(result, outcome=Outcome.REPLAY).authorizes
