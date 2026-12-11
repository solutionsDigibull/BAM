"""Knowledge build cancel on the joined command (FDE role, tenant-context lease).

Sets the cancel request once (a repeat is a no-op, a repeated key answers the version as it is now); the build
worker's heartbeat ends the build, never this. The service's own rollback-and-retry on a lost race with the
worker is not allowed inside a command, so a lost race is an explicit 409 retry. Not mounted by default."""

import uuid

from sbam_contracts.api import ErrorCode
from sbam_contracts.knowledge import KnowledgeVersionOut
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.knowledge import service
from sbam_api.projects.joined import require_fde_active


def cancel_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    kv_id: uuid.UUID,
    key: str | None,
) -> KnowledgeVersionOut:
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> KnowledgeVersionOut:
        require_fde_active(session, user, project_id)
        with operation_correlation(operation):
            try:
                with session.begin_nested():
                    return service._request_cancel_once(
                        session, user, project_id, kv_id, idempotency_key=key
                    )
            except (StaleDataError, IntegrityError):
                raise ApiError(
                    409,
                    ErrorCode.CONFLICT,
                    "Edited at the same time",
                    "The build changed at the same moment; try again.",
                    headers={"Retry-After": "1"},
                ) from None

    return run_joined(
        runtime,
        user,
        business,
        command="knowledge_cancel",
        payload=[str(project_id), str(kv_id)],
        key=operation,
        role=SessionRole.FDE,
        commit_as_flush=True,
    )
