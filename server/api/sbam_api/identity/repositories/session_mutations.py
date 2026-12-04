"""One-use lease+journal mutation in the reader's guarded root transaction.

Does not commit or authorize business writes. The joined command owner must rollback on
any failure and check its final authority/deadline before commit. No route enables this.
"""

import re
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from sqlalchemy import insert, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from sbam_api.identity.repositories.session import GuardedSessionReader
from sbam_api.identity.session_models import CustomerSessionLease, CustomerSessionOperation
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
            raise SessionMutationUnavailableError(
                "session mutation binding or decision unavailable"
            )
        tenant, actor = UUID(self._context.tenant_id), UUID(self._context.actor_id)
        self._used = True  # Even a failed SQL/cleanup path cannot retry this writer.
        updated = self._session.execute(
            update(CustomerSessionLease)
            .where(
                CustomerSessionLease.tenant_id == tenant,
                CustomerSessionLease.actor_id == actor,
                CustomerSessionLease.id == UUID(original.lease.binding.lease_id),
                CustomerSessionLease.admission_id == UUID(original.admission_id),
                CustomerSessionLease.row_version == original.revision,
                CustomerSessionLease.client_id == original.lease.binding.client_id,
                CustomerSessionLease.auth_generation == original.lease_generation,
                CustomerSessionLease.grant_epoch == original.lease.binding.grant_version,
                CustomerSessionLease.deployment_id == original.deployment_id,
                CustomerSessionLease.recovery_generation == original.recovery_generation,
                CustomerSessionLease.deleted_at.is_(None),
            )
            .values(
                last_interactive_at=lease.last_activity_at,
                observed_at=changed.observed_at,
                idle_seconds=int(lease.limits.idle.total_seconds()),
                absolute_seconds=int(lease.limits.absolute.total_seconds()),
                token_seconds=int(lease.limits.token.total_seconds()),
                step_up_seconds=int(lease.limits.step_up.total_seconds()),
                revoked=lease.revoked,
                terminal_reason=changed.terminal_reason,
                row_version=changed.revision,
                updated_at=changed.observed_at,
            )
            .execution_options(synchronize_session=False)
        )
        if not isinstance(updated, CursorResult) or updated.rowcount != 1:
            raise SessionMutationUnavailableError("session mutation revision unavailable")
        self._reader.assert_loaded(self._session, self._context, original)
        self._session.execute(
            insert(CustomerSessionOperation).values(
                tenant_id=tenant,
                actor_id=actor,
                operation_id=result.operation_id,
                fingerprint=journal.fingerprint,
                context_key=(
                    "tenant"
                    if self._context.project_id is None
                    else "project:" + str(UUID(self._context.project_id))
                ),
                result_outcome=result.outcome.value,
                result_reason=result.reason,
                result_revision=result.revision,
                result_expires_at=result.expires_at,
                result_idle_seconds=int(lease.limits.idle.total_seconds()),
                result_absolute_seconds=int(lease.limits.absolute.total_seconds()),
                result_token_seconds=int(lease.limits.token.total_seconds()),
                result_step_up_seconds=int(lease.limits.step_up.total_seconds()),
                deny_until=retain_until,
                row_version=1,
                created_at=changed.observed_at,
                updated_at=changed.observed_at,
            )
        )
        self._session.flush()
        self._reader.assert_loaded(self._session, self._context, original)
