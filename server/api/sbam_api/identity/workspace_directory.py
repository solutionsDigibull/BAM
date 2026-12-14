"""Membership directories for workspace selection (candidate metadata only, never authorization)."""

import logging
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from sbam_api.core.request_session import request_scoped
from sbam_api.core.workspace import Workspace
from sbam_api.db.platform_access import PlatformUnavailableError, PlatformWorkspaces
from sbam_api.identity import repository

log = logging.getLogger("sbam_api.workspace")


def _workspace(row: Sequence[Any] | dict[str, Any]) -> Workspace:
    if isinstance(row, dict):
        tenant_id, name, user_id, roles, status = (
            row["tenant_id"],
            row["tenant_name"],
            row["user_id"],
            row["portal_roles"],
            row["status"],
        )
    else:
        tenant_id, name, user_id, roles, status = row
    return Workspace(
        tenant_id=uuid.UUID(str(tenant_id)),
        tenant_name=str(name),
        user_id=uuid.UUID(str(user_id)),
        roles=frozenset(str(r) for r in (roles or ())),
        status=str(status),
    )


class SqlWorkspaceDirectory:
    """Un-routed deployments and tests: one plain session reads the subject's own rows."""

    def __init__(self, sessions: Callable[[], sessionmaker[Session]]) -> None:
        self.sessions = sessions

    def memberships(self, subject: str) -> Sequence[Workspace]:
        with request_scoped(self.sessions()) as session:
            return [_workspace(row) for row in repository.memberships_of_subject(session, subject)]


class PlatformWorkspaceDirectory:
    """Routed deployments: the reviewed routine of the dedicated workspace-resolution LOGIN. A
    failure is a denial (no workspaces), never a fallback to broader access."""

    def __init__(self, client: PlatformWorkspaces) -> None:
        self.client = client

    def memberships(self, subject: str) -> Sequence[Workspace]:
        try:
            return [_workspace(row) for row in self.client.workspaces_for_subject(subject)]
        except PlatformUnavailableError:
            log.warning("workspace resolution unavailable")
            raise
