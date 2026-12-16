# ruff: noqa: E501
"""The request-path adapter of the central authority (M6): one admission per authenticated request.

Replaces the interim `user_sessions` enforcer. Admission is a security-only transaction on the
caller's own tenant principal (`bam_auth.admit_session_v1`); it commits an ALLOW and a DENY alike so a
terminal state persists. It is NOT a capability for the handler: every write re-holds the authority
in its OWN transaction (`db/write_guard.py` -> `hold_central_v1`/`hold_lease_v1`), so a revocation
that commits between admission and the write is refused, and one that arrives during the write waits.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Request
from sbam_contracts.api import ErrorCode
from sqlalchemy.orm import Session, sessionmaker

from sbam_api.core.auth import ROLE_SUPER_ADMIN, CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.core.request_session import auth_scoped
from sbam_api.identity.repositories import central_authority as authority
from sbam_api.identity.repositories.session_leases import (
    classify,
    limits_for,
    session_expired,
)
from sbam_api.identity.session_policy import Activity, strictest

CONTINUE_PATH = "/auth/session/continue"
BACKGROUND_HEADER = "x-bam-background"

__all__ = ["BACKGROUND_HEADER", "CONTINUE_PATH", "CentralSessionGate", "SessionState", "authority"]


@dataclass(frozen=True)
class SessionState:
    """What the session endpoints report (server clock)."""

    expires_at: datetime
    idle_expires_at: datetime
    step_up_fresh: bool = False


class CentralSessionGate:
    def __init__(
        self,
        sessions: Callable[[], sessionmaker[Session]],
        issuer: str,
        operator_sessions: Callable[[], sessionmaker[Session]] | None = None,
        account_sessions: Callable[[], sessionmaker[Session]] | None = None,
    ) -> None:
        self.sessions, self.issuer = sessions, issuer
        # The platform channel for NO-TENANT accounts (a verified account that has not selected a workspace).
        # Unset: such a request FAILS CLOSED (there is no tenant login to admit it through).
        self.account_sessions = account_sessions
        # The platform channel for NULL-tenant operators (R-F2: under routing a tenant-less request cannot
        # use `sessions`). Unset: the legacy single-database factory.
        self.operator_sessions = operator_sessions or sessions

    def admit(self, user: CurrentUser, request: Request) -> SessionState:
        if user.tenant_id is None:
            # A platform operator (super-admin, no tenant) is admitted through the OPERATOR
            # authority (`bam_platform.operator_admit_v1`) on the platform channel, not a
            # tenant-routed login. Any other tenant-less caller has no session to enforce.
            if ROLE_SUPER_ADMIN in user.roles:
                return self._admit_operator(user, request)
            return self._admit_account(user, request)
        if not user.session_id:
            raise session_expired("token carries no session identifier")
        if user.auth_time is None or user.auth_time <= 0:
            raise session_expired("token carries no authentication time")
        activity = classify(
            request.method,
            explicit_continue=request.method == "POST" and request.url.path.endswith(CONTINUE_PATH),
            background=request.headers.get(BACKGROUND_HEADER) == "1",
        )
        limits = strictest(limits_for(user.roles))
        with auth_scoped(self.sessions()) as session:
            result = authority.admit(
                session,
                issuer=self.issuer,
                subject=user.keycloak_sub,
                sid=user.session_id,
                client=user.client_id or "unknown",
                user_id=user.user_id,
                auth_time=datetime.fromtimestamp(user.auth_time, UTC),
                idle_seconds=int(limits.idle.total_seconds()),
                absolute_seconds=int(limits.absolute.total_seconds()),
                human=activity in (Activity.HUMAN_COMMAND, Activity.EXPLICIT_CONTINUE),
            )
            session.commit()  # an ALLOW's activity and a DENY's terminal state both persist
        if result.outcome != "ALLOW" or result.expires_at is None or result.idle_expires_at is None:
            raise session_expired(result.reason or "no current authority")
        return SessionState(result.expires_at, result.idle_expires_at)

    def _admit_account(self, user: CurrentUser, request: Request) -> SessionState:
        """A no-tenant account: admitted through the ACCOUNT authority on the platform channel
        (`bam_platform.account_admit_v1`), so a revoked / logged-out-everywhere session is a 401 here too.
        """
        if self.account_sessions is None:
            raise session_expired("no account session authority")
        if not user.session_id:
            raise session_expired("token carries no session identifier")
        if user.auth_time is None or user.auth_time <= 0:
            raise session_expired("token carries no authentication time")
        activity = classify(
            request.method,
            explicit_continue=request.method == "POST" and request.url.path.endswith(CONTINUE_PATH),
            background=request.headers.get(BACKGROUND_HEADER) == "1",
        )
        limits = strictest(limits_for(user.roles))
        try:
            with self.account_sessions()() as session:
                result = authority.account_admit(
                    session,
                    issuer=self.issuer,
                    subject=user.keycloak_sub,
                    sid=user.session_id,
                    auth_time=datetime.fromtimestamp(user.auth_time, UTC),
                    idle_seconds=int(limits.idle.total_seconds()),
                    absolute_seconds=int(limits.absolute.total_seconds()),
                    human=activity in (Activity.HUMAN_COMMAND, Activity.EXPLICIT_CONTINUE),
                )
                session.commit()
        except Exception:  # fail closed: an unreachable authority admits nobody
            raise session_expired("account authority unavailable") from None
        if result.outcome != "ALLOW" or result.expires_at is None or result.idle_expires_at is None:
            raise session_expired(result.reason or "no current authority")
        return SessionState(result.expires_at, result.idle_expires_at)

    def _admit_operator(self, user: CurrentUser, request: Request) -> SessionState:
        if not user.session_id:
            raise session_expired("token carries no session identifier")
        if user.auth_time is None or user.auth_time <= 0:
            raise session_expired("token carries no authentication time")
        activity = classify(
            request.method,
            explicit_continue=request.method == "POST" and request.url.path.endswith(CONTINUE_PATH),
            background=request.headers.get(BACKGROUND_HEADER) == "1",
        )
        limits = strictest(limits_for(user.roles))
        with (
            self.operator_sessions()() as session
        ):  # platform channel; operators are not tenant-routed
            result = authority.operator_admit(
                session,
                issuer=self.issuer,
                subject=user.keycloak_sub,
                sid=user.session_id,
                auth_time=datetime.fromtimestamp(user.auth_time, UTC),
                idle_seconds=int(limits.idle.total_seconds()),
                absolute_seconds=int(limits.absolute.total_seconds()),
                human=activity in (Activity.HUMAN_COMMAND, Activity.EXPLICIT_CONTINUE),
            )
            session.commit()
        if result.outcome != "ALLOW" or result.expires_at is None or result.idle_expires_at is None:
            raise session_expired(result.reason or "no current authority")
        return SessionState(result.expires_at, result.idle_expires_at)

    def revoke_current(self, user: CurrentUser) -> None:
        if not user.session_id:
            return
        if user.tenant_id is None:
            if ROLE_SUPER_ADMIN in user.roles:
                with self.operator_sessions()() as session:
                    authority.operator_revoke_session(
                        session, issuer=self.issuer, sid=user.session_id
                    )
                    session.commit()
            elif self.account_sessions is not None:
                with self.account_sessions()() as session:
                    authority.account_revoke_session(
                        session, issuer=self.issuer, sid=user.session_id
                    )
                    session.commit()
            return
        with auth_scoped(self.sessions()) as session:
            authority.revoke_session(session, issuer=self.issuer, sid=user.session_id)
            session.commit()

    def revoke_all(self, user: CurrentUser) -> int:
        if not user.session_id:
            return 0
        if (
            user.tenant_id is None
        ):  # an account that never selected a workspace: the account authority
            # Never answer "signed out everywhere" when nothing was revoked: a 204 here would be
            # false assurance after a suspected compromise. Operators have no logout-everywhere
            # authority yet (follow-up: bam_platform.operator_revoke_all_v1); a missing account
            # authority is a misconfiguration. Both refuse; the caller can still sign this session out.
            if ROLE_SUPER_ADMIN in user.roles:
                raise ApiError(
                    501,
                    ErrorCode.SERVICE_UNAVAILABLE,
                    "Sign out everywhere is not available for operator accounts",
                    "Other sessions were NOT revoked (this session is signed out). Disable the operator principal to cut off every session.",
                )
            if self.account_sessions is None:
                raise ApiError(
                    503,
                    ErrorCode.SERVICE_UNAVAILABLE,
                    "Sign out everywhere is unavailable",
                    "No account session authority is configured; other sessions were NOT revoked.",
                )
            with self.account_sessions()() as session:
                epoch = authority.account_revoke_all(
                    session, issuer=self.issuer, subject=user.keycloak_sub, sid=user.session_id
                )
                session.commit()
                return epoch
        with auth_scoped(self.sessions()) as session:
            epoch = authority.revoke_all(
                session, issuer=self.issuer, subject=user.keycloak_sub, sid=user.session_id
            )
            session.commit()
            return epoch

    def retire_binding(self, session: Session, *, subject: str, reason: str) -> int:
        """In the CALLER's business transaction (a deactivation/role change commits both or neither)."""
        return authority.retire_binding(session, subject=subject, reason=reason)
