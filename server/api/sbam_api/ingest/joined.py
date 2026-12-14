# ruff: noqa: E501
"""The document access link on the joined command (FDE role, tenant-context lease).

Issuing a download link writes an audit row, so it is a command: a revoked session can no longer mint
one. The route is a GET, and an archived project may still be READ, so the in-transaction guard is the
assignment only (`require_assigned_fde`: member FOR SHARE), not the archived check. Not mounted by
default (`app.state.joined_commands`)."""

import uuid

from sbam_contracts.documents import DocumentAccess
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.ingest import access
from sbam_api.projects.joined import require_assigned_fde


def issue_access_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    secret: str | None,
    key: str | None,
) -> DocumentAccess:
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> DocumentAccess:
        require_assigned_fde(session, user, project_id)
        with operation_correlation(operation):
            return access.apply_issue_access(session, user, project_id, document_id, secret)

    return run_joined(
        runtime,
        user,
        business,
        command="document_access_issue",
        payload=[str(project_id), str(document_id)],
        key=operation,
        role=SessionRole.FDE,
    )
