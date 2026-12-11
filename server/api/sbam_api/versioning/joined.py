"""Start a patch version (a frozen Sub-Skill opens for change) on the joined command (FDE role).

Pure database writer (three state-machine moves + audit, no Temporal): the assignment and active project are
re-verified IN the transaction and the service's single commit is adapted to the command's. The patch key is
the caller's Idempotency-Key (`patch:{key}:*` transition keys and the audit key make a repeat a no-op). Not
mounted by default (`app.state.joined_commands`)."""

import uuid

from sbam_contracts.workflow_versions import NewVersionRequest, NewVersionStarted
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects.joined import require_fde_active
from sbam_api.versioning import service


def start_patch_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    sub_skill_id: uuid.UUID,
    body: NewVersionRequest,
    key: str,
) -> NewVersionStarted:
    def business(session: Session) -> NewVersionStarted:
        require_fde_active(session, user, project_id)
        with operation_correlation(key):
            return service.start_patch(session, user, project_id, workflow_id, sub_skill_id, body, key)

    return run_joined(
        runtime,
        user,
        business,
        command="workflow_patch_start",
        payload=[str(project_id), str(workflow_id), str(sub_skill_id), body.model_dump(mode="json")],
        key=key,
        role=SessionRole.FDE,
        commit_as_flush=True,
    )
