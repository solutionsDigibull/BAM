"""Workflow endpoints (TD §8.4, E8.1):

* `GET P/workflows`: the project's Workflows, newest MAJOR first.
* `PATCH P/workflows/{workflow_id}`: rename only (`WorkflowRename`; any other field is 422).
  `If-Match` required (428 missing, 412 stale); CERTIFIED / FROZEN → 423.

There is no route to create a Workflow: SBAM creates it when a SOW version is approved, so a POST
answers 405.
"""

from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from sbam_contracts.api import Page
from sbam_contracts.projects import WorkflowRename, WorkflowSummary
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, fde
from sbam_api.core.conventions import etag, not_found
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions
from sbam_api.projects.guard import active_project
from sbam_api.workflows import service
from sbam_api.workflows.repository import WorkflowRepository

router = APIRouter(tags=["workflows"])

Project = Annotated[UUID, Depends(active_project)]  # assigned FDE; archived: writes 409
User = Annotated[CurrentUser, Depends(fde)]


def db(request: Request) -> Iterator[Session]:
    """The request's one session (#670): shared with the auth path, closed when the request ends."""
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]


@router.get("/projects/{project_id}/workflows")
def workflows(project_id: Project, user: User, session: Db) -> Page[WorkflowSummary]:
    rows = service.list_workflows(session, user, project_id)
    return Page[WorkflowSummary](items=[service.summary(r) for r in rows])


@router.patch("/projects/{project_id}/workflows/{workflow_id}")
def rename(
    project_id: Project,
    workflow_id: UUID,
    body: WorkflowRename,
    user: User,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> WorkflowSummary:
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        row = service.rename(session, user, project_id, workflow_id, body, if_match)
    else:
        from sbam_api.workflows import joined  # lazy: import cycle

        done = joined.rename_via_runtime(
            runtime, user, project_id, workflow_id, body, if_match, idempotency_key
        )
        found = WorkflowRepository(session, user.context(project_id)).get(done)
        if found is None:
            raise not_found()
        row = found
    response.headers["ETag"] = etag(row.row_version)
    return service.summary(row)
