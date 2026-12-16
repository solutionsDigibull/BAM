"""The SQL implementation of the `SuperAdminGrants` port (ADR 0049)."""

from collections.abc import Callable

from sqlalchemy.orm import Session, sessionmaker

from sbam_api.core.request_session import request_scoped
from sbam_api.super_admin import repository


class SqlSuperAdminGrants:
    def __init__(self, sessions: Callable[[], sessionmaker[Session]]) -> None:
        self.sessions = sessions

    def is_granted(self, keycloak_sub: str) -> bool:
        # the request's own session (A-12), read on every call: no cache
        with request_scoped(self.sessions()) as session:
            return repository.is_granted(session, keycloak_sub)
