"""Server-authoritative session enforcement for customer accounts (M6).

The browser, Auth.js cookie and Keycloak tokens are transport; this module decides whether a
verified token may still act. It applies the pure policy in `session_policy` (idle, absolute,
revocation, binding, freshness) to a persisted lease keyed by issuer + Keycloak `sid`:

* Enrollment on first sighting. Absolute lifetime counts from the token's authentication time, never
  from enrollment, so a refreshed or replayed token cannot start a new clock. A token authenticated
  before the user's `sessions_valid_after` horizon (logout-all, password/MFA reset, deactivation,
  role change) is refused.
* Activity. Only classified human activity moves `last_activity_at` (non-safe methods, or the
  explicit continue call), at most once per `touch_interval`. Reads, polling, streams, refresh and
  prefetch are `BACKGROUND` and never extend a session.
* Denial is terminal: an expired/revoked lease is stamped revoked and cannot be resurrected;
  reauthentication produces a new `sid` and therefore a new lease.
* One row lock (`FOR UPDATE` on the lease) in one short transaction; no external I/O under the lock.
"""

import hashlib
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sbam_contracts.api import ErrorCode
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from sbam_api.core.conventions import ApiError
from sbam_api.identity.models import User, UserSession
from sbam_api.identity.session_policy import (
    Activity,
    Binding,
    Decision,
    Denial,
    Lease,
    Limits,
    SessionRole,
    defaults,
    evaluate,
)

log = logging.getLogger("sbam_api.session")

ROLE_ORDER = (SessionRole.OPERATOR, SessionRole.ADMIN, SessionRole.FDE)  # strictest first
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
TOUCH_INTERVAL = timedelta(seconds=15)
AUTH_TIME_LEEWAY = timedelta(seconds=30)


def session_expired(reason: str) -> ApiError:
    return ApiError(
        401,
        ErrorCode.UNAUTHENTICATED,
        "Session expired",
        f"Your session has ended ({reason}). Sign in again.",
        headers={"WWW-Authenticate": 'Bearer error="invalid_token"', "X-Session-State": "expired"},
    )


def reauth_required() -> ApiError:
    return ApiError(
        401,
        ErrorCode.UNAUTHENTICATED,
        "Recent sign-in required",
        "This action needs a fresh sign-in.",
        headers={"WWW-Authenticate": 'Bearer error="insufficient_user_authentication"'},
    )


def roles_to_policy(roles: frozenset[str]) -> tuple[SessionRole, ...]:
    held = tuple(role for role in ROLE_ORDER if role.value in roles)
    if not held:
        raise session_expired("no session policy for this account")
    return held


def limits_for(
    roles: frozenset[str], overrides: dict[SessionRole, Limits] | None = None
) -> tuple[Limits, ...]:
    return tuple((overrides or {}).get(role) or defaults(role) for role in roles_to_policy(roles))


def classify(method: str, *, explicit_continue: bool = False, background: bool = False) -> Activity:
    """What kind of activity a request is. Safe methods are never activity; the explicit call is."""
    if explicit_continue:
        return Activity.EXPLICIT_CONTINUE
    if background or method.upper() in SAFE_METHODS:
        return Activity.BACKGROUND
    return Activity.HUMAN_COMMAND


@dataclass(frozen=True)
class SessionState:
    lease_id: uuid.UUID
    expires_at: datetime
    idle_expires_at: datetime
    step_up_fresh: bool
    limits: Limits
    activity_at: datetime | None


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _binding(row: UserSession) -> Binding:
    return Binding(
        issuer=row.issuer,
        subject=row.subject,
        keycloak_sid=row.keycloak_sid,
        lease_id=str(row.id),
        client_id=row.client_id or "-",
        tenant_id=str(row.tenant_id),
        grant_version=0,
    )


class SessionEnforcer:
    def __init__(
        self,
        issuer: str,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        touch_interval: timedelta = TOUCH_INTERVAL,
        overrides: dict[SessionRole, Limits] | None = None,
    ) -> None:
        self.issuer, self.clock = issuer, clock
        self.touch_interval, self.overrides = touch_interval, overrides

    # -- request path -------------------------------------------------------------------------

    def admit(
        self,
        session: Session,
        *,
        tenant_id: uuid.UUID,
        subject: str,
        sid: str | None,
        client_id: str | None,
        roles: frozenset[str],
        auth_time: int | None,
        issued_at: int | None,
        activity: Activity,
    ) -> SessionState:
        """Admit the request or raise 401. Commits its own short transaction."""
        if not sid:
            raise session_expired("token carries no session identifier")
        now = self.clock()
        policy = roles_to_policy(roles)
        current = limits_for(roles, self.overrides)
        # The authentication anchor is the SIGNED active-authentication time and nothing else: a
        # missing one is never replaced by "now" (it would grant a fresh absolute lifetime), and one
        # in the future (beyond clock-skew leeway) is refused instead of silently clamped.
        if auth_time is None or auth_time <= 0:
            raise session_expired("token carries no authentication time")
        authenticated = datetime.fromtimestamp(auth_time, UTC)
        if authenticated > now + AUTH_TIME_LEEWAY:
            raise session_expired("authentication time is in the future")
        authenticated = min(authenticated, now)
        user_id = uuid.UUID(subject) if _is_uuid(subject) else None
        horizon = None
        if user_id is not None:
            horizon = session.execute(
                select(User.sessions_valid_after).where(
                    User.tenant_id == tenant_id, User.id == user_id
                )
            ).scalar_one_or_none()
        if horizon is not None and authenticated < _utc(horizon):
            session.rollback()
            raise session_expired("signed out everywhere")
        row = session.execute(
            select(UserSession)
            .where(
                UserSession.tenant_id == tenant_id,
                UserSession.issuer == self.issuer,
                UserSession.keycloak_sid == sid,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if row is None:
            strict = min(current, key=lambda lim: lim.absolute)
            if now >= authenticated + strict.absolute:
                session.rollback()
                raise session_expired("session lifetime reached")
            row = UserSession(
                tenant_id=tenant_id,
                issuer=self.issuer,
                subject=subject,
                keycloak_sid=sid,
                client_id=client_id,
                role=policy[0].value,
                authenticated_at=authenticated,
                last_activity_at=now,
                idle_seconds=int(min(lim.idle for lim in current).total_seconds()),
                absolute_seconds=int(min(lim.absolute for lim in current).total_seconds()),
                created_by=subject,
            )
            session.add(row)
            session.flush()
        # Exact retained binding: this request must be the enrolled issuer/subject/sid/client.
        if row.subject != subject or (row.client_id or None) != (client_id or None):
            row.revoked_at, row.revoked_reason = row.revoked_at or now, "binding_changed"
            session.commit()
            raise session_expired(Denial.BINDING.value)
        current_idle = int(min(lim.idle for lim in current).total_seconds())
        current_abs = int(min(lim.absolute for lim in current).total_seconds())
        if current_idle < row.idle_seconds or current_abs < row.absolute_seconds:
            # Caps only ever tighten for the life of a lease (demotion applies at once, a later
            # loosening of configuration or roles never lengthens an enrolled session).
            row.idle_seconds = min(row.idle_seconds, current_idle)
            row.absolute_seconds = min(row.absolute_seconds, current_abs)
            row.updated_at = now
        lease = Lease(
            binding=_binding(row),
            created_at=_utc(row.authenticated_at),  # policy needs ordering only
            authenticated_at=_utc(row.authenticated_at),
            last_activity_at=_utc(row.last_activity_at),
            limits=Limits(
                timedelta(seconds=row.idle_seconds),
                timedelta(seconds=row.absolute_seconds),
                timedelta(minutes=5),
                timedelta(minutes=5),
            ),
            revoked=row.revoked_at is not None,
            step_up_at=_utc(row.step_up_at) if row.step_up_at else None,
        )
        decision = _evaluate(lease, row, current, now, activity)
        if decision.denial is not None:
            if row.revoked_at is None:
                row.revoked_at, row.revoked_reason = now, decision.denial.value
                session.commit()
            else:
                session.rollback()
            raise session_expired(decision.denial.value)
        if (
            decision.activity_at is not None
            and now - _utc(row.last_activity_at) >= self.touch_interval
        ):
            row.last_activity_at = decision.activity_at
            row.updated_at = now
            session.commit()
        else:
            session.commit()
        idle_at = _utc(row.last_activity_at) + timedelta(seconds=row.idle_seconds)
        return SessionState(
            row.id,
            decision.expires_at,
            idle_at,
            decision.step_up_fresh,
            decision.effective_limits,
            decision.activity_at,
        )

    # -- revocation ----------------------------------------------------------------------------

    def revoke_session(
        self, session: Session, *, tenant_id: uuid.UUID, sid: str, reason: str
    ) -> int:
        now = self.clock()
        result: Any = session.execute(
            update(UserSession)
            .where(
                UserSession.tenant_id == tenant_id,
                UserSession.issuer == self.issuer,
                UserSession.keycloak_sid == sid,
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=now, revoked_reason=reason[:64], updated_at=now)
        )
        return int(result.rowcount)

    def revoke_subject(
        self, session: Session, *, tenant_id: uuid.UUID, subject: str, reason: str
    ) -> int:
        """Logout everywhere: revoke every live lease AND raise the subject's horizon so a token
        minted before this instant cannot enroll a new lease. Idempotent; the caller commits."""
        now = self.clock()
        if _is_uuid(subject):  # protocol order: user/grants (R4) BEFORE leases (R5)
            session.execute(
                update(User)
                .where(User.tenant_id == tenant_id, User.id == uuid.UUID(subject))
                .values(sessions_valid_after=now)
            )
        result: Any = session.execute(
            update(UserSession)
            .where(
                UserSession.tenant_id == tenant_id,
                UserSession.issuer == self.issuer,
                UserSession.subject == subject,
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=now, revoked_reason=reason[:64], updated_at=now)
        )
        return int(result.rowcount)


def _evaluate(
    lease: Lease, row: UserSession, current: tuple[Limits, ...], now: datetime, activity: Activity
) -> Decision:
    return evaluate(
        lease, current_binding=_binding(row), current_limits=current, now=now, activity=activity
    )


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def digest(value: str) -> str:
    """Stable non-reversible id for logs (never log a sid or subject)."""
    return hashlib.sha256(value.encode()).hexdigest()[:12]


__all__ = [
    "Denial",
    "SessionEnforcer",
    "classify",
    "limits_for",
    "reauth_required",
    "session_expired",
]
