"""One-use lease+journal mutation in the reader's guarded root transaction.

Does not commit or authorize business writes. The joined command owner must rollback on
any failure and check its final authority/deadline before commit. No route enables this.
"""

import logging
import re
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from sbam_api.db.auth_write_sql import SQLSTATE
from sbam_api.identity.repositories import central_authority as central
from sbam_api.identity.repositories.session import GuardedSessionReader
from sbam_api.identity.session_policy import strictest
from sbam_api.identity.session_transactions import (
    Commit,
    CustomerContext,
    Journal,
    Outcome,
    SessionSnapshot,
)


class SessionMutationUnavailableError(RuntimeError):
    """Caller must rollback; no error payload or commit success is exposed."""


class GuardedSessionMutations:
    def __init__(
        self, session: Session, context: CustomerContext, reader: GuardedSessionReader
    ) -> None:
        self._session, self._context, self._reader = session, context, reader
        self._used = False

    def apply(
        self,
        original: SessionSnapshot,
        changed: SessionSnapshot,
        journal: Journal,
        *,
        retain_until: datetime,
    ) -> None:
        if self._used:
            raise SessionMutationUnavailableError("session mutation already attempted")
        self._reader.assert_loaded(self._session, self._context, original)
        result = journal.result
        lease = changed.lease
        expected_expiry = min(
            lease.authenticated_at + lease.limits.absolute,
            lease.last_activity_at + lease.limits.idle,
        )
        original_expiry = min(
            original.lease.authenticated_at + lease.limits.absolute,
            original.lease.last_activity_at + lease.limits.idle,
        )
        if (
            original.context != self._context
            or journal.context != self._context
            or replace(
                changed,
                lease=original.lease,
                revision=original.revision,
                observed_at=original.observed_at,
                terminal_reason=original.terminal_reason,
            )
            != original
            or replace(
                lease,
                limits=original.lease.limits,
                last_activity_at=original.lease.last_activity_at,
                revoked=original.lease.revoked,
            )
            != original.lease
            or changed.revision != original.revision + 1
            or changed.observed_at < original.observed_at
            or not original.lease.last_activity_at <= lease.last_activity_at <= changed.observed_at
            or strictest((original.lease.limits, lease.limits)) != lease.limits
            or any(
                not cap.total_seconds().is_integer()
                for cap in (
                    lease.limits.idle,
                    lease.limits.absolute,
                    lease.limits.token,
                    lease.limits.step_up,
                )
            )
            or (original.lease.revoked and not lease.revoked)
            or result.committed != Commit.YES
            or result.outcome not in (Outcome.ALLOW, Outcome.DENY)
            or result.revision != changed.revision
            or result.effective_limits != lease.limits
            or result.expires_at != expected_expiry
            or not re.fullmatch(r"[0-9a-f]{64}", journal.fingerprint)
            or not isinstance(retain_until, datetime)
            or retain_until.utcoffset() is None
            or retain_until
            < max(
                changed.observed_at,
                expected_expiry,
                original.lease.authenticated_at + original.lease.limits.absolute,
            )
            or (
                result.outcome == Outcome.ALLOW
                and (
                    lease.revoked
                    or changed.terminal_reason is not None
                    or changed.admission_revoked
                    or changed.admission_generation != changed.lease_generation
                    or changed.observed_at >= original_expiry
                )
            )
            or (
                result.outcome == Outcome.DENY
                and (not lease.revoked or changed.terminal_reason != result.reason)
            )
        ):
            logging.getLogger(
                __name__
            ).warning(  # operator-only: the decision the caller sees as a 503
                "session mutation refused: decision outcome=%s reason=%s",
                result.outcome,
                result.reason,
            )
            raise SessionMutationUnavailableError(
                "session mutation binding or decision unavailable"
            )
        tenant, actor = UUID(self._context.tenant_id), UUID(self._context.actor_id)
        self._used = True  # Even a failed SQL/cleanup path cannot retry this writer.
        context_key = (
            "tenant"
            if self._context.project_id is None
            else "project:" + str(UUID(self._context.project_id))
        )
        try:
            central.apply_lease_mutation(
                self._session,
                lease=UUID(original.lease.binding.lease_id),
                admission=UUID(original.admission_id),
                actor=actor,
                expected=original.revision,
                client=original.lease.binding.client_id,
                auth_generation=original.lease_generation,
                grant_epoch=original.lease.binding.grant_version,
                deployment=original.deployment_id,
                recovery=original.recovery_generation,
                last_interactive=lease.last_activity_at,
                observed=changed.observed_at,
                idle=int(lease.limits.idle.total_seconds()),
                absolute=int(lease.limits.absolute.total_seconds()),
                token=int(lease.limits.token.total_seconds()),
                step_up=int(lease.limits.step_up.total_seconds()),
                revoked=lease.revoked,
                terminal=changed.terminal_reason,
                new_version=changed.revision,
                operation_id=result.operation_id,
                fingerprint=journal.fingerprint,
                context_key=context_key,
                outcome=result.outcome.value,
                reason=result.reason,
                result_revision=result.revision,
                result_expires=result.expires_at,
                deny_until=retain_until,
            )
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) == SQLSTATE:
                raise SessionMutationUnavailableError(
                    "session mutation revision unavailable"
                ) from None
            raise
        del tenant
        self._reader.assert_loaded(self._session, self._context, original)
        self._session.flush()
        self._reader.assert_loaded(self._session, self._context, original)
