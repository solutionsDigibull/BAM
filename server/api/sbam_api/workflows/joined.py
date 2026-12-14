# ruff: noqa: E501
"""Workflow writers on the joined customer command. Not mounted by default: a route uses these only
when `app.state.joined_commands` is set (see `identity/joined_runtime.py`)."""

import uuid

from sbam_contracts.projects import WorkflowRename
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects.joined import require_fde_active
from sbam_api.workflows import service


def rename_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: WorkflowRename,
    if_match: str | None,
    key: str | None,
) -> uuid.UUID:
    """Rename under the joined command. FDE writer on the tenant-context lease: the assignment and the
    project's active state are re-verified HERE under FOR SHARE locks (member, then project), in the
    same transaction as the write; the route's `active_project` guard is not trusted. No `project_id` on
    the command: the admission creates no per-project lease (same shape as `set_goal_via_runtime`).
    """
    # one id for the journal and the audit row's correlation
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> uuid.UUID:
        require_fde_active(session, user, project_id)
        return service.apply_rename(
            session, user, project_id, workflow_id, body, if_match, correlation_id=operation
        ).id

    return run_joined(
        runtime,
        user,
        business,
        command="workflow_rename",
        payload=[str(project_id), str(workflow_id), body.name, if_match],
        key=operation,
        role=SessionRole.FDE,
    )
