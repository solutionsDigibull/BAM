"""Strict SQL-row decoding for the disabled customer session adapter.

These functions do not query, acquire guards, enroll, commit, or authorize. A future
adapter must select scoped rows under the reviewed authority locks, with PostgreSQL
role/RLS and commit evidence. No default recovery fence or runtime registration exists.
"""

import re
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sbam_api.identity.session_models import (
    CustomerAdmission,
    CustomerSessionLease,
    CustomerSessionOperation,
)
from sbam_api.identity.session_policy import Binding, Lease, Limits
from sbam_api.identity.session_transactions import (
    TERMINAL_REASONS,
    Commit,
    CustomerContext,
    Journal,
    Outcome,
    Result,
    SessionSnapshot,
)


def _positive(value: int) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("invalid stored session state")
    return value


def _time(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("invalid stored session state")
    return value.astimezone(UTC)


def _context_key(context: CustomerContext) -> str:
    # UUID normalization belongs to this SQL boundary, not the generic policy types.
    UUID(context.tenant_id)
    UUID(context.actor_id)
    return "tenant" if context.project_id is None else "project:" + str(UUID(context.project_id))


def _scoped(tenant: UUID, actor: UUID, context: CustomerContext) -> None:
    if str(tenant) != context.tenant_id or str(actor) != context.actor_id:
        raise ValueError("invalid stored session binding")


def _limits(idle: int, absolute: int, token: int, step_up: int) -> Limits:
    values = tuple(_positive(value) for value in (idle, absolute, token, step_up))
    if values[1] > 43200:
        raise ValueError("invalid stored session state")
    return Limits(*(timedelta(seconds=value) for value in values))


def decode_snapshot(
    admission: CustomerAdmission, row: CustomerSessionLease, context: CustomerContext
) -> SessionSnapshot:
    """Decode exact related scoped rows, not an unverified browser binding.

    Current authority and recovery permits remain separate required ports. Admission
    generation mismatch/revocation is retained for the coordinator's terminal denial.
    """
    _scoped(admission.tenant_id, admission.actor_id, context)
    _scoped(row.tenant_id, row.actor_id, context)
    if not all(
        isinstance(value, UUID) and value.int
        for value in (admission.principal_id, admission.issuer_id, admission.family_id)
    ):
        raise ValueError("invalid stored central binding")
    for captured in (
        admission.principal_security_epoch,
        admission.family_generation,
        admission.tenant_binding_revision,
    ):
        _positive(captured)
    if (
        admission.deleted_at is not None
        or row.deleted_at is not None
        or row.admission_id != admission.id
        or (str(row.project_id) if row.project_id is not None else None) != context.project_id
        or row.context_key != _context_key(context)
        or type(row.revoked) is not bool
        or type(admission.revoked) is not bool
        or (row.terminal_reason is None) != (not row.revoked)
        or (admission.terminal_reason is None) != (not admission.revoked)
        or (
            admission.terminal_reason is not None
            and admission.terminal_reason not in TERMINAL_REASONS
        )
    ):
        raise ValueError("invalid stored session binding")
    authenticated, observed = _time(row.initial_auth_at), _time(row.observed_at)
    step_up = _time(row.step_up_at) if row.step_up_at is not None else None
    if (
        _time(row.last_interactive_at) > observed
        or (step_up is not None and step_up > observed)
        or _time(admission.deny_until) < _time(admission.latest_full_auth_at)
    ):
        raise ValueError("invalid stored session state")
    return SessionSnapshot(
        context=context,
        admission_id=str(admission.id),
        admission_generation=_positive(admission.auth_generation),
        lease_generation=_positive(row.auth_generation),
        admission_revoked=admission.revoked,
        deployment_id=row.deployment_id,
        recovery_generation=_positive(row.recovery_generation),
        lease=Lease(
            binding=Binding(
                admission.issuer,
                admission.subject,
                admission.keycloak_sid,
                str(row.id),
                row.client_id,
                context.tenant_id,
                _positive(row.grant_epoch),
            ),
            created_at=_time(row.created_at),
            authenticated_at=authenticated,
            last_activity_at=_time(row.last_interactive_at),
            limits=_limits(
                row.idle_seconds, row.absolute_seconds, row.token_seconds, row.step_up_seconds
            ),
            revoked=row.revoked,
            step_up_at=step_up,
        ),
        revision=_positive(row.row_version),
        observed_at=observed,
        terminal_reason=row.terminal_reason,
    )


def decode_journal(
    row: CustomerSessionOperation, context: CustomerContext, operation_id: str
) -> Journal:
    """Decode committed history as REPLAY, which can never authorize a new action.

    Adapter must obtain this row through a committed, scoped read; an ORM object alone
    proves neither commit nor writer ownership. Stored outcome remains allow/deny only.
    """
    _scoped(row.tenant_id, row.actor_id, context)
    if (
        row.deleted_at is not None
        or row.operation_id != operation_id
        or row.context_key != _context_key(context)
        or not re.fullmatch(r"[0-9a-f]{64}", row.fingerprint)
        or _time(row.deny_until) < _time(row.created_at)
        or row.result_outcome not in {Outcome.ALLOW, Outcome.DENY}
    ):
        raise ValueError("invalid stored session journal")
    caps = (
        row.result_idle_seconds,
        row.result_absolute_seconds,
        row.result_token_seconds,
        row.result_step_up_seconds,
    )
    limits = None
    if any(value is not None for value in caps):
        idle, absolute, token, step_up = caps
        if idle is None or absolute is None or token is None or step_up is None:
            raise ValueError("invalid stored session journal")
        limits = _limits(idle, absolute, token, step_up)
    expires = _time(row.result_expires_at) if row.result_expires_at is not None else None
    if expires is not None and expires > _time(row.deny_until):
        raise ValueError("invalid stored session journal")
    if row.result_outcome == Outcome.ALLOW and row.result_revision is None:
        raise ValueError("invalid stored session journal")
    result = Result(
        operation_id,
        Outcome(row.result_outcome),
        row.result_reason,
        Commit.YES,
        _positive(row.result_revision) if row.result_revision is not None else None,
        expires,
        limits,
    )
    # Reconstruct via the same validation while dropping all authorization semantics.
    return Journal(
        context,
        row.fingerprint,
        Result(
            result.operation_id,
            Outcome.REPLAY,
            result.reason,
            result.committed,
            result.revision,
            result.expires_at,
            result.effective_limits,
        ),
    )
