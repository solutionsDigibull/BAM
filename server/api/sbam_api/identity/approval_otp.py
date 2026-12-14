"""Actor/session-bound approval primitive. Persist decisions under a PostgreSQL row lock.

No I/O here: callers resolve a separate approval key from runtime secrets and enqueue email in
their transaction. Login OTP has its own Keycloak key and is never verified by this module.
"""

import hashlib
import hmac
import json
import secrets
from collections.abc import Callable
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


# --- key versions, rotation and abuse budgets (A-07, A-08) --------------------------------------


class ApprovalKeyring:
    """Versioned approval keys: sign with the active one, verify with the version a digest carries.

    Rotation is two deploy steps and never invalidates a pending approval early: add version N+1 and
    make it active (new approvals sign with it; approvals issued under N, at most `TTL` old, still
    verify), then retire N once `TTL` has passed. A digest whose version is unknown or retired fails
    closed: the intent is concealed exactly like a mismatched actor, no attempt is charged.
    """

    def __init__(self, keys: dict[int, bytes], active: int) -> None:
        if not keys or active not in keys:
            raise ValueError("an active approval key version is required")
        for version, key in keys.items():
            if type(version) is not int or version < 1 or len(key) != 32:
                raise ValueError("approval key versions are positive ints with 32-byte keys")
        if len({key for key in keys.values()}) != len(keys):
            raise ValueError("approval key versions must hold distinct keys")
        self._keys, self.active = dict(keys), active

    def key(self, version: int) -> bytes | None:
        return self._keys.get(version)

    def retired(self, version: int) -> "ApprovalKeyring":
        """The keyring without `version` (never the active one)."""
        if version == self.active:
            raise ValueError("the active approval key cannot be retired")
        return ApprovalKeyring({v: k for v, k in self._keys.items() if v != version}, self.active)


@dataclass(frozen=True)
class VersionedApproval:
    issued: IssuedApproval
    key_version: int


def issue_versioned(
    keyring: ApprovalKeyring,
    intent_id: UUID,
    actor_sub: str,
    actor_session_id: str,
    operation: PrivilegedAccountIntent,
    now: datetime,
    *,
    approval_email: str,
) -> VersionedApproval:
    key = keyring.key(keyring.active)
    if key is None:  # pragma: no cover - constructor guarantees it
        raise ValueError("active approval key missing")
    issued = issue(
        key,
        intent_id,
        actor_sub,
        actor_session_id,
        operation,
        now,
        approval_email=approval_email,
    )
    return VersionedApproval(issued, keyring.active)


def verify_versioned(
    keyring: ApprovalKeyring,
    key_version: int,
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
    key = keyring.key(key_version)
    if key is None:
        return None  # retired/unknown key: conceal, never charge an attempt or reveal why
    return verify(
        key,
        binding,
        stored_digest,
        current,
        actor_sub=actor_sub,
        actor_session_id=actor_session_id,
        approval_email=approval_email,
        code=code,
        now=now,
    )


class AttemptBudget:
    """Bounded failed-attempt budget per key (account id or client address) over a window.

    A per-intent budget (`MAX_ATTEMPTS`) stops guessing one code; this stops one account or address
    from spreading guesses over many intents/sessions (a six-digit code has only 10**6 values).
    In-process and bounded in memory; production shares it through the rate-window table like the
    API limiter. `blocked` is checked BEFORE a code is compared and `record_failure` after a miss.
    """

    def __init__(
        self,
        limit: int,
        window: timedelta,
        *,
        max_keys: int = 10_000,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if limit < 1 or window <= timedelta(0) or max_keys < 1:
            raise ValueError("positive limit, window and key bound required")
        self.limit, self.window, self.max_keys = limit, window, max_keys
        self._clock = clock or (lambda: datetime.now(UTC))
        self._failures: dict[str, list[datetime]] = {}

    def _prune(self, key: str, now: datetime) -> list[datetime]:
        recent = [t for t in self._failures.get(key, []) if now - t < self.window]
        if recent:
            self._failures[key] = recent
        else:
            self._failures.pop(key, None)
        return recent

    def blocked(self, key: str) -> bool:
        return len(self._prune(key, _aware(self._clock()))) >= self.limit

    def record_failure(self, key: str) -> None:
        now = _aware(self._clock())
        if key not in self._failures and len(self._failures) >= self.max_keys:
            oldest = min(self._failures, key=lambda k: self._failures[k][-1])
            del self._failures[oldest]  # bounded memory: a flood of keys evicts the stalest
        self._failures.setdefault(key, []).append(now)
        self._prune(key, now)
