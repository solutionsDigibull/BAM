"""Actor/session-bound approval primitive. Persist decisions under a PostgreSQL row lock.

No I/O here: callers resolve a separate approval key from runtime secrets and enqueue email in
their transaction. Login OTP has its own Keycloak key and is never verified by this module.
"""

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from pydantic import SecretStr, TypeAdapter
from sbam_contracts.account_approval import ApprovalState, PrivilegedAccountIntent
from sbam_contracts.identity import Email

TTL = timedelta(minutes=5)
MAX_ATTEMPTS = 3
_EMAIL: TypeAdapter[str] = TypeAdapter(Email)


def _aware(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("approval timestamps require a time zone")
    return value.astimezone(UTC)


@dataclass(frozen=True)
class ApprovalBinding:
    intent_id: UUID
    actor_sub: str
    actor_session_id: str
    approval_email: str
    operation: PrivilegedAccountIntent
    expires_at: datetime


@dataclass(frozen=True)
class IssuedApproval:
    binding: ApprovalBinding
    code: SecretStr = field(repr=False)
    digest: bytes = field(repr=False)


@dataclass(frozen=True)
class ApprovalDecision:
    state: ApprovalState = ApprovalState.PENDING
    attempts: int = 0
    accepted: bool = False

    def __post_init__(self) -> None:
        if self.attempts < 0:
            raise ValueError("approval attempts cannot be negative")
        if self.accepted and self.state != ApprovalState.CONSUMED:
            raise ValueError("only consumed approval can be accepted")


def _digest(key: bytes, binding: ApprovalBinding, code: str) -> bytes:
    if len(key) != 32:
        raise ValueError("approval key must contain 32 bytes")
    if not binding.actor_sub or not binding.actor_session_id:
        raise ValueError("approval requires an authenticated actor and session")
    operation = binding.operation
    # Array encoding avoids delimiter collisions; version/domain separate this from login OTP.
    payload = json.dumps(
        [
            "sbam-account-approval-v1",
            str(binding.intent_id),
            binding.actor_sub,
            binding.actor_session_id,
            binding.approval_email,
            operation.purpose,
            str(operation.tenant_id) if operation.tenant_id else None,
            operation.target_email,
            operation.target_role,
            str(operation.target_user_id) if operation.target_user_id else None,
            sorted(str(project) for project in operation.project_ids),
            _aware(binding.expires_at).isoformat(),
            code,
        ],
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hmac.digest(key, payload, hashlib.sha256)


def issue(
    key: bytes,
    intent_id: UUID,
    actor_sub: str,
    actor_session_id: str,
    operation: PrivilegedAccountIntent,
    now: datetime,
    *,
    approval_email: str,
) -> IssuedApproval:
    binding = ApprovalBinding(
        intent_id,
        actor_sub,
        actor_session_id,
        _EMAIL.validate_python(approval_email),
        operation,
        _aware(now) + TTL,
    )
    code = f"{secrets.randbelow(1_000_000):06d}"
    return IssuedApproval(binding, SecretStr(code), _digest(key, binding, code))


def verify(
    key: bytes,
    binding: ApprovalBinding,
    stored_digest: bytes,
    current: ApprovalDecision,
    *,
    actor_sub: str,
    actor_session_id: str,
    approval_email: str,
    code: SecretStr,
    now: datetime,
) -> ApprovalDecision | None:
    """None means conceal the intent (404), without charging another actor's attempt budget.

    accepted is an outcome of this call, never a durable authorization flag: retries of a
    consumed decision always return accepted=False. Persist state/attempts and the provisioning
    job/audit together; perform external calls only after committing that transaction.
    """
    if (
        actor_sub != binding.actor_sub
        or actor_session_id != binding.actor_session_id
        or _EMAIL.validate_python(approval_email) != binding.approval_email
    ):
        return None
    if current.state != ApprovalState.PENDING:
        return ApprovalDecision(current.state, current.attempts)
    if _aware(now) >= _aware(binding.expires_at):
        return ApprovalDecision(ApprovalState.EXPIRED, current.attempts)
    if current.attempts >= MAX_ATTEMPTS:
        return ApprovalDecision(ApprovalState.LOCKED, current.attempts)
    raw = code.get_secret_value()
    matched = hmac.compare_digest(_digest(key, binding, raw), stored_digest)
    valid = len(raw) == 6 and raw.isascii() and raw.isdigit()
    if valid and matched:
        return ApprovalDecision(ApprovalState.CONSUMED, current.attempts, accepted=True)
    attempts = current.attempts + 1
    return ApprovalDecision(
        ApprovalState.LOCKED if attempts == MAX_ATTEMPTS else ApprovalState.PENDING, attempts
    )
