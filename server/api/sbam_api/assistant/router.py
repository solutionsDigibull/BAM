"""The FDE's assistant thread, per user and project (cross-device memory).

GET /api/v1/projects/{id}/assistant-thread -> the caller's own thread (empty before a save), ETag
PUT /api/v1/projects/{id}/assistant-thread -> replace it; `If-Match` required ("0" for the first)
"""

import uuid
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response
from sbam_contracts.projects import AssistantMessage, AssistantThread, AssistantThreadPut
from sqlalchemy.orm import Session

from sbam_api.assistant import service
from sbam_api.core.auth import CurrentUser, fde
from sbam_api.core.conventions import etag
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.request_session import private_scoped
from sbam_api.db.session import app_sessions
from sbam_api.projects.guard import active_project

router = APIRouter(tags=["assistant"])

Fde = Annotated[CurrentUser, Depends(fde)]
FdeProject = Annotated[uuid.UUID, Depends(active_project)]  # assigned FDE; archived: writes 409


def db(request: Request) -> Iterator[Session]:
    with private_scoped(app_sessions(request.app.state)) as session:
        yield session


Db = Annotated[Session, Depends(db)]


def _out(
    project_id: uuid.UUID, view: tuple[list[AssistantMessage], int], response: Response
) -> AssistantThread:
    messages, version = view
    response.headers["ETag"] = etag(version)
    return AssistantThread(project_id=project_id, messages=messages)


@router.get("/projects/{project_id}/assistant-thread")
def get_assistant_thread(
    project_id: FdeProject, user: Fde, session: Db, response: Response
) -> AssistantThread:
    return _out(project_id, service.get(session, user, project_id), response)


@router.put("/projects/{project_id}/assistant-thread")
def put_assistant_thread(
    project_id: FdeProject,
    body: AssistantThreadPut,
    user: Fde,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> AssistantThread:
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        return _out(project_id, service.put(session, user, project_id, body, if_match), response)
    from sbam_api.assistant import joined  # lazy: import cycle

    view = joined.put_via_runtime(runtime, user, project_id, body, if_match, idempotency_key)
    return _out(project_id, view, response)
