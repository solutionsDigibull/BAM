"""The request-path adapter of `SessionEnforcer` (M6): one admission per authenticated request."""

from collections.abc import Callable
from datetime import datetime

from fastapi import Request
from sqlalchemy.orm import Session, sessionmaker

from sbam_api.core.auth import CurrentUser
from sbam_api.core.request_session import auth_scoped
from sbam_api.identity.repositories.session_leases import SessionEnforcer, SessionState, classify

CONTINUE_PATH = "/auth/session/continue"
BACKGROUND_HEADER = "x-bam-background"


class SqlSessionGate:
    def __init__(
        self,
        sessions: Callable[[], sessionmaker[Session]],
        enforcer: SessionEnforcer,
    ) -> None:
        self.sessions, self.enforcer = sessions, enforcer

    def admit(self, user: CurrentUser, request: Request) -> SessionState | None:
        if user.tenant_id is None:
            return None  # platform operators use the separate restricted channel (not tenant data)
        activity = classify(
            request.method,
            explicit_continue=request.method == "POST" and request.url.path.endswith(CONTINUE_PATH),
            background=request.headers.get(BACKGROUND_HEADER) == "1",
        )
        with auth_scoped(self.sessions()) as session:
            return self.enforcer.admit(
                session,
                tenant_id=user.tenant_id,
                subject=user.keycloak_sub,
                sid=user.session_id,
                client_id=user.client_id,
                roles=user.roles,
                auth_time=user.auth_time,
                issued_at=None,
                activity=activity,
            )

    def revoke_current(self, user: CurrentUser) -> None:
        if user.tenant_id is None or not user.session_id:
            return
        with auth_scoped(self.sessions()) as session:
            self.enforcer.revoke_session(
                session, tenant_id=user.tenant_id, sid=user.session_id, reason="logout"
            )
            session.commit()

    def revoke_all(self, user: CurrentUser) -> int:
        if user.tenant_id is None:
            return 0
        with auth_scoped(self.sessions()) as session:
            count = self.enforcer.revoke_subject(
                session, tenant_id=user.tenant_id, subject=user.keycloak_sub, reason="logout_all"
            )
            session.commit()
            return count


def clock_now() -> datetime:  # pragma: no cover - indirection for tests
    from datetime import UTC

    return datetime.now(UTC)
