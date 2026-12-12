"""One-use joined customer command on an already guarded root; no route wiring.

Only trusted SQL domain/audit callbacks may be supplied. No provider, HTTP, SMTP or
Temporal effects under locks. Return values are committed command receipts, never
capabilities authorizing a subsequent transaction. Credential context owns final close.
"""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import TypeVar

from sqlalchemy import event
from sqlalchemy.orm import Session

from sbam_api.identity.repositories.central_authority import bound_fingerprint
from sbam_api.identity.repositories.customer_authority import CustomerAuthorityGuard
from sbam_api.identity.repositories.session import GuardedSessionReader
from sbam_api.identity.repositories.session_mutations import GuardedSessionMutations
from sbam_api.identity.session_transactions import (
    Commit,
    Coordinator,
    Journal,
    Outcome,
    RecoveryPermit,
    Request,
    Result,
    SessionSnapshot,
)

T = TypeVar("T")


@dataclass(frozen=True)
class CommandReceipt[T]:
    security: Result
    value: T | None = field(default=None, repr=False)
    cleanup_complete: bool = True


class _LateDenialError(Exception):
    def __init__(self, changed: SessionSnapshot, result: Result) -> None:
        self.changed, self.result = changed, result


class JoinedCustomerCommand:
    """Adopt root ownership for ONE command. Caller must not reuse it afterwards.

    A failed/unacknowledged commit reports UNKNOWN; no automatic retry occurs. Reconcile
    the immutable journal in a fresh guarded transaction. This is not an enrollment path.
    """

    def __init__(
        self,
        session: Session,
        authority: CustomerAuthorityGuard,
        reader: GuardedSessionReader,
        permit: RecoveryPermit,
        *,
        clock: Callable[[], datetime],
        audit: Callable[[Session, Request, Result], None],
    ) -> None:
        self._session, self._authority, self._reader = session, authority, reader
        self._permit, self._clock, self._audit = permit, clock, audit
        self._root = session.get_transaction()
        self._connection = session.connection() if self._root is not None else None
        self._connection_root = (
            self._connection.get_transaction() if self._connection is not None else None
        )
        self._permit_commit = False
        self._commit_guard_installed = False
        self._used = False
        self._cleanup_complete = True
        self._ownership_lost = False
        self._observed: datetime | None = None

    def _now(self, request: Request) -> datetime:
        instant = self._clock()
        if (
            not isinstance(instant, datetime)
            or instant.utcoffset() is None
            or (self._observed is not None and instant < self._observed)
            or self._permit.context != request.context
            or not timedelta(0) < self._permit.valid_until - instant <= timedelta(seconds=60)
        ):
            raise ValueError("joined command fence unavailable")
        self._observed = instant.astimezone(UTC)
        return self._observed

    def _root_check(self) -> None:
        if (
            self._root is None
            or self._session.get_transaction() is not self._root
            or not self._session.in_transaction()
            or not self._session.is_active
            or self._connection is None
            or self._connection.closed
            or self._connection.get_transaction() is not self._connection_root
        ):
            self._ownership_lost = self._root is not None
            raise ValueError("joined command root unavailable")

    def _decide(
        self,
        request: Request,
        original: SessionSnapshot,
        accepted: SessionSnapshot | None = None,
    ) -> tuple[SessionSnapshot, Result]:
        authority = self._authority.current()
        instant = self._now(request)
        changed, result = Coordinator._decide(request, original, authority, self._permit, instant)
        if changed is None:
            raise ValueError("joined command state unavailable")
        if accepted is not None and result.outcome == Outcome.ALLOW:
            # Business/SQL waiting cannot create additional human activity.
            changed = replace(
                changed,
                lease=replace(
                    changed.lease,
                    last_activity_at=accepted.lease.last_activity_at,
                ),
            )
            result = replace(
                result,
                expires_at=min(
                    changed.lease.authenticated_at + changed.lease.limits.absolute,
                    changed.lease.last_activity_at + changed.lease.limits.idle,
                ),
            )
        return changed, result

    def _before_commit(self, session: Session) -> None:
        if not self._permit_commit and not session.in_nested_transaction():
            raise ValueError("joined command owns root commit")

    def execute(
        self,
        request: Request,
        business: Callable[[Session], T],
        *,
        retain_until: datetime,
        command_digest: str,
    ) -> CommandReceipt[T]:
        if self._used:
            return self._execute(
                request, business, retain_until=retain_until, command_digest=command_digest
            )
        try:
            event.listen(self._session, "before_commit", self._before_commit)
            self._commit_guard_installed = True
        except Exception:
            self._used = True
            self._cleanup_complete = False
            try:
                self._session.rollback()
            except Exception:
                self._cleanup_complete = False
            return CommandReceipt(
                Result(
                    request.operation_id,
                    Outcome.UNAVAILABLE,
                    "security_state_unavailable",
                    Commit.NO,
                ),
                cleanup_complete=False,
            )
        try:
            receipt = self._execute(
                request, business, retain_until=retain_until, command_digest=command_digest
            )
        finally:
            self._permit_commit = False
            try:
                event.remove(self._session, "before_commit", self._before_commit)
                self._commit_guard_installed = False
            except Exception:
                self._cleanup_complete = False
        if not self._cleanup_complete:
            return CommandReceipt(
                replace(
                    receipt.security,
                    outcome=Outcome.UNAVAILABLE,
                    reason="security_state_unavailable",
                ),
                cleanup_complete=False,
            )
        return receipt

    def _execute(
        self,
        request: Request,
        business: Callable[[Session], T],
        *,
        retain_until: datetime,
        command_digest: str,
    ) -> CommandReceipt[T]:
        if self._used:
            return CommandReceipt(
                Result(
                    request.operation_id,
                    Outcome.UNAVAILABLE,
                    "security_state_unavailable",
                    Commit.NO,
                ),
                cleanup_complete=self._cleanup_complete,
            )
        self._used = True
        committing = acknowledged = False
        value: T | None = None
        try:
            if not isinstance(command_digest, str) or not re.fullmatch(
                r"[0-9a-f]{64}", command_digest
            ):
                raise ValueError("joined command intent unavailable")
            fingerprint = hashlib.sha256(
                ("joined-command-v1:" + request.fingerprint + ":" + command_digest).encode()
            ).hexdigest()
            self._root_check()
            self._authority.assert_held(self._session, request.context)
            self._now(request)
            prior = self._reader.lookup(request.operation_id)
            if prior is not None:
                if (
                    prior.context != request.context
                    or prior.result.operation_id != request.operation_id
                    or prior.result.committed != Commit.YES
                    or prior.result.outcome != Outcome.REPLAY
                ):
                    raise ValueError("joined command journal unavailable")
                self._now(request)
                self._session.rollback()
                if prior.fingerprint != bound_fingerprint(
                    request.context.tenant_id,
                    request.context.actor_id,
                    request.binding.lease_id,
                    request.operation_id,
                    fingerprint,
                ):
                    return CommandReceipt(
                        Result(
                            request.operation_id, Outcome.CONFLICT, "operation_conflict", Commit.NO
                        )
                    )
                return CommandReceipt(replace(prior.result, outcome=Outcome.REPLAY))
            original = self._reader.load(request.binding)
            if original is None:
                self._session.rollback()
                return CommandReceipt(
                    Result(request.operation_id, Outcome.DENY, "unknown_session", Commit.NO)
                )
            if original.context != request.context or original.lease.binding != request.binding:
                raise ValueError("joined command session scope unavailable")
            changed, result = self._decide(request, original)
            accepted = changed
            if result.outcome == Outcome.ALLOW:
                try:
                    authority_input = self._authority.current()
                    with self._session.begin_nested():
                        nested = self._session.get_nested_transaction()
                        value = business(self._session)
                        self._root_check()
                        if nested is None or self._session.get_nested_transaction() is not nested:
                            raise ValueError("joined command savepoint unavailable")
                        self._session.flush()
                        # Parent rows remain locked. Nested callbacks cannot acquire new
                        # authority; policy expiry uses original state at fresh server time.
                        instant = self._now(request)
                        latest, decision = Coordinator._decide(
                            request,
                            original,
                            authority_input,
                            self._permit,
                            instant,
                        )
                        if latest is None:
                            raise ValueError("joined command state unavailable")
                        if decision.outcome != Outcome.ALLOW:
                            raise _LateDenialError(latest, decision)
                    self._root_check()
                    changed, result = self._decide(request, original, accepted)
                    if result.outcome != Outcome.ALLOW:
                        # Savepoint release already completed: refuse whole root rather
                        # than retaining business writes after a later expired check.
                        raise ValueError("joined command late refusal")
                except _LateDenialError as denied:
                    value = None
                    changed, result = denied.changed, denied.result
                    self._root_check()
                    self._authority.assert_held(self._session, request.context)
            self._reader.assert_loaded(self._session, request.context, original)
            self._audit(self._session, request, result)
            self._root_check()
            self._session.flush()
            self._reader.assert_loaded(self._session, request.context, original)
            GuardedSessionMutations(self._session, request.context, self._reader).apply(
                original,
                changed,
                Journal(request.context, fingerprint, result),
                retain_until=retain_until,
            )
            self._root_check()
            final, checked = self._decide(request, original, accepted)
            if result.outcome == Outcome.ALLOW and (
                checked.outcome != Outcome.ALLOW
                or checked.effective_limits != result.effective_limits
                or result.expires_at is None
                or self._now(request) >= result.expires_at
            ):
                raise ValueError("joined command final refusal")
            if result.outcome == Outcome.DENY and final.lease.limits != changed.lease.limits:
                raise ValueError("joined command final policy changed")
            self._root_check()
            committing = True
            self._permit_commit = True
            self._session.commit()
            self._permit_commit = False
            acknowledged = True
            instant = self._now(request)
            if (
                result.outcome == Outcome.ALLOW
                and result.expires_at is not None
                and instant >= result.expires_at
            ):
                return CommandReceipt(
                    replace(result, outcome=Outcome.UNAVAILABLE, reason="post_commit_expired")
                )
            return CommandReceipt(result, value if result.outcome == Outcome.ALLOW else None)
        except Exception:
            cleanup_complete = True
            try:
                self._session.rollback()
            except Exception:
                cleanup_complete = False
            self._cleanup_complete = cleanup_complete
            return CommandReceipt(
                Result(
                    request.operation_id,
                    Outcome.UNAVAILABLE,
                    "security_state_unavailable",
                    (
                        Commit.YES
                        if acknowledged
                        else Commit.UNKNOWN
                        if committing or self._ownership_lost
                        else Commit.NO
                    ),
                ),
                cleanup_complete=cleanup_complete,
            )
