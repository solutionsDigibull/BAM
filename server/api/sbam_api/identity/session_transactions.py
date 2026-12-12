"""Customer session security transactions; required ports, no runtime/default store.

Adapters must authenticate the caller and acquire current authority guards before session
locks. This module never verifies a bearer token, calls an IdP, or authorizes business writes.
"""

import hashlib
import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Protocol

from sbam_api.identity.session_policy import (
    Activity,
    Binding,
    Denial,
    Lease,
    Limits,
    evaluate,
    strictest,
)

TERMINAL_REASONS = {
    "revoked",
    "binding_changed",
    "no_current_grant",
    "absolute_expired",
    "idle_expired",
    "generation_superseded",
    "admission_revoked",
    "recovery_changed",
}
COMMITTED_DENIAL_REASONS = TERMINAL_REASONS | {"unknown_session"}
RESULT_REASONS = COMMITTED_DENIAL_REASONS | {
    "allowed",
    "unknown_session",
    "security_state_unavailable",
    "post_commit_expired",
    "operation_conflict",
}


def _time(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("aware server time required")
    return value.astimezone(UTC)


def _name(value: str) -> bool:
    return (
        isinstance(value, str) and 0 < len(value) <= 255 and all(32 < ord(c) < 127 for c in value)
    )


@dataclass(frozen=True)
class CustomerContext:
    actor_id: str
    tenant_id: str
    project_id: str | None = None

    def __post_init__(self) -> None:
        if not all(_name(v) for v in (self.actor_id, self.tenant_id)) or (
            self.project_id is not None and not _name(self.project_id)
        ):
            raise ValueError("invalid customer context")


@dataclass(frozen=True)
class RecoveryPermit:
    """Trusted externally leased fence, not a stored SQL epoch or a browser assertion.

    Provider must fence/drain old copies before generation changes. No implementation
    or source of authority is supplied by this record. Acquisition occurs outside SQL.
    """

    context: CustomerContext
    deployment_id: str
    generation: int
    valid_until: datetime

    def __post_init__(self) -> None:
        if not _name(self.deployment_id) or type(self.generation) is not int or self.generation < 1:
            raise ValueError("invalid recovery permit")
        _time(self.valid_until)


@dataclass(frozen=True)
class SessionSnapshot:
    context: CustomerContext
    admission_id: str
    admission_generation: int
    lease_generation: int
    admission_revoked: bool
    deployment_id: str
    recovery_generation: int
    lease: Lease
    revision: int
    observed_at: datetime
    terminal_reason: str | None = None

    def __post_init__(self) -> None:
        if (
            not _name(self.admission_id)
            or not _name(self.deployment_id)
            or self.context.tenant_id != self.lease.binding.tenant_id
            or any(
                type(v) is not int or v < 1
                for v in (
                    self.admission_generation,
                    self.lease_generation,
                    self.recovery_generation,
                    self.revision,
                )
            )
            or type(self.admission_revoked) is not bool
            or type(self.lease.revoked) is not bool
            or (
                self.terminal_reason is not None
                and (self.terminal_reason not in TERMINAL_REASONS or not self.lease.revoked)
            )
            or _time(self.observed_at) < _time(self.lease.created_at)
        ):
            raise ValueError("invalid stored session snapshot")


@dataclass(frozen=True)
class CurrentAuthority:
    context: CustomerContext
    binding: Binding
    limits: tuple[Limits, ...]


class Operation(StrEnum):
    EVALUATE = "evaluate"
    REVOKE_LEASE = "revoke_lease"


class Outcome(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    REPLAY = "replay"
    CONFLICT = "conflict"
    UNAVAILABLE = "unavailable"


class Commit(StrEnum):
    NO = "no"
    YES = "yes"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Request:
    """Internal authenticated binding only; never parse this directly from HTTP JSON."""

    operation_id: str
    context: CustomerContext
    binding: Binding
    operation: Operation = Operation.EVALUATE
    activity: Activity = Activity.BACKGROUND

    def __post_init__(self) -> None:
        if (
            not _name(self.operation_id)
            or self.context.tenant_id != self.binding.tenant_id
            or not isinstance(self.operation, Operation)
            or not isinstance(self.activity, Activity)
        ):
            raise ValueError("invalid session operation")

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(
            json.dumps(
                {
                    "context": asdict(self.context),
                    "binding": asdict(self.binding),
                    "operation": self.operation,
                    "activity": self.activity,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()


@dataclass(frozen=True)
class Result:
    operation_id: str
    outcome: Outcome
    reason: str
    committed: Commit
    revision: int | None = None
    expires_at: datetime | None = None
    effective_limits: Limits | None = None

    def __post_init__(self) -> None:
        if (
            not _name(self.operation_id)
            or not isinstance(self.outcome, Outcome)
            or not isinstance(self.committed, Commit)
            or self.reason not in RESULT_REASONS
            or (self.outcome == Outcome.ALLOW and self.reason != "allowed")
            or (self.outcome == Outcome.DENY and self.reason not in COMMITTED_DENIAL_REASONS)
            or (
                self.outcome == Outcome.REPLAY
                and self.reason not in COMMITTED_DENIAL_REASONS | {"allowed"}
            )
            or (self.outcome == Outcome.CONFLICT and self.reason != "operation_conflict")
            or (
                self.outcome == Outcome.UNAVAILABLE
                and self.reason not in {"security_state_unavailable", "post_commit_expired"}
            )
            or (self.revision is not None and (type(self.revision) is not int or self.revision < 1))
            or (
                self.outcome == Outcome.ALLOW
                and (self.expires_at is None or self.effective_limits is None)
            )
        ):
            raise ValueError("invalid security result")
        if self.expires_at is not None:
            _time(self.expires_at)

    @property
    def authorizes(self) -> bool:
        return self.outcome == Outcome.ALLOW and self.committed == Commit.YES


@dataclass(frozen=True)
class Journal:
    context: CustomerContext
    fingerprint: str
    result: Result


class Transaction(Protocol):
    """Guarded isolated security transaction, never a caller's business ORM session.

    Open acquires reviewed Tenant/Project authority guards before admission/lease locks;
    current_authority rereads under those guards. No later acquisition of parent locks.
    save/record stage, flush does not commit, commit is explicit, exit rolls back uncommitted
    work and closes. Row binding, epochs, uniqueness, actual-role privileges and all writer
    serialization must be proved by the future SQL adapter; a Protocol cannot prove them.
    """

    def lookup(self, operation_id: str) -> Journal | None: ...
    def load(self, binding: Binding) -> SessionSnapshot | None: ...
    def current_authority(self, state: SessionSnapshot) -> CurrentAuthority | None: ...
    def save(self, state: SessionSnapshot) -> None: ...
    def record(self, journal: Journal) -> None: ...
    def flush(self) -> None: ...
    def commit(self) -> None: ...


class ClockUnavailableError(Exception):
    pass


class Coordinator:
    """Required ports only; does not enroll or silently recreate a missing session."""

    def __init__(
        self,
        transaction: Callable[[CustomerContext], AbstractContextManager[Transaction]],
        recovery_fence: Callable[[CustomerContext], RecoveryPermit],
        clock: Callable[[], datetime],
    ) -> None:
        self.transaction, self.recovery_fence, self.clock = transaction, recovery_fence, clock

    def execute(self, request: Request) -> Result:
        acknowledged, committing = False, False
        previous_time: datetime | None = None

        def now() -> datetime:
            nonlocal previous_time
            instant = _time(self.clock())
            if previous_time is not None and instant < previous_time:
                raise ClockUnavailableError()
            previous_time = instant
            return instant

        def permit_valid(permit: RecoveryPermit, instant: datetime) -> None:
            if permit.context != request.context or instant >= _time(permit.valid_until):
                raise ClockUnavailableError()

        try:
            start = now()
            permit = self.recovery_fence(request.context)  # no connection or row lock held
            instant = now()
            permit_valid(permit, instant)
            if _time(permit.valid_until) > start + timedelta(seconds=60):
                raise ClockUnavailableError()
            with self.transaction(request.context) as tx:
                prior = tx.lookup(request.operation_id)
                if prior is not None:
                    if (
                        prior.context != request.context
                        or prior.result.operation_id != request.operation_id
                        or prior.result.committed != Commit.YES
                    ):
                        raise ValueError("foreign operation journal")
                    permit_valid(permit, now())
                    if prior.fingerprint != request.fingerprint:
                        return Result(
                            request.operation_id, Outcome.CONFLICT, "operation_conflict", Commit.NO
                        )
                    acknowledged = True
                    # An old committed authorization is not a new current authorization.
                    return replace(prior.result, outcome=Outcome.REPLAY)

                original = tx.load(request.binding)
                if original is not None and (
                    original.context != request.context or original.lease.binding != request.binding
                ):
                    original = None  # do not mutate a foreign or wrong-client/session record
                authority = tx.current_authority(original) if original is not None else None
                instant = now()  # load/authority may have waited; no pre-wait decision
                permit_valid(permit, instant)
                updated, result = self._decide(request, original, authority, permit, instant)
                if updated is not None:
                    tx.save(updated)
                tx.record(Journal(request.context, request.fingerprint, result))
                tx.flush()
                # Authority is read again after the blocking flush under the same guards.
                authority = tx.current_authority(original) if original is not None else None
                instant = now()
                permit_valid(permit, instant)
                if original is not None:
                    terminal, latest = self._decide(request, original, authority, permit, instant)
                    if updated is None or terminal is None:
                        raise ValueError("missing staged security state")
                    caps = strictest((updated.lease.limits, terminal.lease.limits))
                    if result.outcome == Outcome.DENY:
                        # A captured terminal denial is not undone by a later looser observation.
                        terminal = replace(
                            updated, lease=replace(updated.lease, limits=caps), observed_at=instant
                        )
                        latest = replace(
                            result,
                            effective_limits=caps,
                            expires_at=min(
                                _time(original.lease.authenticated_at) + caps.absolute,
                                _time(original.lease.last_activity_at) + caps.idle,
                            ),
                        )
                    elif latest.authorizes:
                        # Database waiting is not additional human activity.
                        accepted = updated.lease.last_activity_at
                        terminal = replace(
                            terminal,
                            lease=replace(terminal.lease, limits=caps, last_activity_at=accepted),
                        )
                        latest = replace(
                            latest,
                            effective_limits=caps,
                            expires_at=min(
                                _time(original.lease.authenticated_at) + caps.absolute,
                                _time(accepted) + caps.idle,
                            ),
                        )
                    if not latest.authorizes:
                        terminal = replace(terminal, lease=replace(terminal.lease, limits=caps))
                        latest = replace(
                            latest,
                            effective_limits=caps,
                            expires_at=min(
                                _time(original.lease.authenticated_at) + caps.absolute,
                                _time(original.lease.last_activity_at) + caps.idle,
                            ),
                        )
                    if terminal != updated or latest != result:
                        tx.save(terminal)
                        result = latest
                        tx.record(Journal(request.context, request.fingerprint, result))
                        tx.flush()
                        if result.authorizes:
                            final_authority = tx.current_authority(original)
                            instant = now()
                            permit_valid(permit, instant)
                            _, final = self._decide(
                                request, original, final_authority, permit, instant
                            )
                            if (
                                not final.authorizes
                                or final.effective_limits is None
                                or result.effective_limits is None
                                or strictest((final.effective_limits, result.effective_limits))
                                != result.effective_limits
                            ):
                                # Bounded refusal instead of an endless retry loop.
                                raise ClockUnavailableError()
                        else:
                            permit_valid(permit, now())
                committing = True
                tx.commit()
                acknowledged = True
            if not acknowledged:
                return Result(
                    request.operation_id,
                    Outcome.UNAVAILABLE,
                    "security_state_unavailable",
                    Commit.UNKNOWN if committing else Commit.NO,
                )
            instant = now()  # context cleanup/commit can block too
            permit_valid(permit, instant)
            if result.authorizes and result.expires_at is not None and instant >= result.expires_at:
                return replace(result, outcome=Outcome.UNAVAILABLE, reason="post_commit_expired")
            return result
        except Exception:  # never include store/fence/provider diagnostics in a public result
            return Result(
                request.operation_id,
                Outcome.UNAVAILABLE,
                "security_state_unavailable",
                Commit.YES if acknowledged else Commit.UNKNOWN if committing else Commit.NO,
            )

    @staticmethod
    def _decide(
        request: Request,
        state: SessionSnapshot | None,
        authority: CurrentAuthority | None,
        permit: RecoveryPermit,
        instant: datetime,
    ) -> tuple[SessionSnapshot | None, Result]:
        if state is None:
            return None, Result(request.operation_id, Outcome.DENY, "unknown_session", Commit.YES)
        if instant < _time(state.observed_at):
            raise ClockUnavailableError()
        if authority is not None and (
            authority.context != state.context
            or replace(authority.binding, grant_version=state.lease.binding.grant_version)
            != state.lease.binding
        ):
            raise ValueError("foreign authority")
        decision = evaluate(
            state.lease,
            current_binding=authority.binding if authority else state.lease.binding,
            current_limits=authority.limits if authority else (),
            now=instant,
            activity=(
                request.activity if request.operation == Operation.EVALUATE else Activity.BACKGROUND
            ),
        )
        if decision.denial == Denial.CLOCK:
            raise ClockUnavailableError()
        reason = state.terminal_reason if state.lease.revoked else None
        if state.admission_revoked:
            reason = "admission_revoked"
        elif state.admission_generation != state.lease_generation:
            reason = "generation_superseded"
        elif (
            state.deployment_id != permit.deployment_id
            or state.recovery_generation != permit.generation
        ):
            reason = "recovery_changed"
        if reason is None:
            reason = (
                "revoked"
                if request.operation == Operation.REVOKE_LEASE
                else str(decision.denial)
                if decision.denial
                else "allowed"
            )
        allowed = reason == "allowed"
        lease = replace(
            state.lease,
            limits=decision.effective_limits,
            revoked=not allowed or state.lease.revoked,
            last_activity_at=(
                decision.activity_at
                if allowed and decision.activity_at
                else state.lease.last_activity_at
            ),
        )
        changed = replace(
            state,
            lease=lease,
            revision=state.revision + 1,
            observed_at=instant,
            terminal_reason=None if allowed else reason,
        )
        return changed, Result(
            request.operation_id,
            Outcome.ALLOW if allowed else Outcome.DENY,
            reason,
            Commit.YES,
            changed.revision,
            decision.expires_at,
            decision.effective_limits,
        )
