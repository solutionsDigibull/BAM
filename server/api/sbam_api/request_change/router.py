"""Request change routes (#767). W is `/projects/{project_id}/workflows/{workflow_id}`."""

from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from sbam_contracts.request_change import ChangeNoteList, RequestChangeAccepted, RequestChangeCreate
from sbam_contracts.runs import RunAccepted
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, fde
from sbam_api.core.conventions import validate_idempotency_key
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions
from sbam_api.projects.guard import active_project
from sbam_api.request_change import new_version, service
from sbam_api.temporal.deps import temporal_client

router = APIRouter(tags=["request-change"])

Project = Annotated[UUID, Depends(active_project)]  # assigned FDE; archived: writes 409
User = Annotated[CurrentUser, Depends(fde)]


def db(request: Request) -> Iterator[Session]:
    """The request's one session (#670): shared with the auth path, closed when the request ends."""
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]
W = "/projects/{project_id}/workflows/{workflow_id}"


@router.get(W + "/request-change")
def change_notes(project_id: Project, workflow_id: UUID, user: User, session: Db) -> ChangeNoteList:
    """The notes of the Workflow's current version, with what became of each."""
    return service.list_notes(session, user, project_id, workflow_id)


@router.post(W + "/request-change", status_code=202, response_model=RequestChangeAccepted)
async def request_change(
    project_id: Project,
    workflow_id: UUID,
    body: RequestChangeCreate,
    request: Request,
    user: User,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> RequestChangeAccepted:
    key = validate_idempotency_key(idempotency_key)
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.request_change import joined  # lazy: import cycle

        return await joined.request_change_via_runtime(
            runtime, app_sessions(request.app.state), lambda: temporal_client(request), user,
            project_id, workflow_id, body, key,
        )  # fmt: skip
    return await service.request_change(
        app_sessions(request.app.state),
        lambda: temporal_client(request),
        user,
        project_id,
        workflow_id,
        body,
        key,
    )


@router.post(W + "/request-change/new-version", status_code=202, response_model=RunAccepted)
async def request_change_new_version(
    project_id: Project,
    workflow_id: UUID,
    request: Request,
    user: User,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> RunAccepted:
    """#872: the next PATCH version of a frozen Workflow from its QUEUED change notes; builds,
    certifies and freezes it (Commit then replaces Staging)."""
    key = validate_idempotency_key(idempotency_key)
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.request_change import joined  # lazy: import cycle

        return RunAccepted(
            run=await joined.new_version_via_runtime(
                runtime, app_sessions(request.app.state), lambda: temporal_client(request), user,
                project_id, workflow_id, key,
            )
        )  # fmt: skip
    run = await new_version.open_new_version(
        app_sessions(request.app.state),
        lambda: temporal_client(request),
        user,
        project_id,
        workflow_id,
        key,
    )
    return RunAccepted(run=run)
