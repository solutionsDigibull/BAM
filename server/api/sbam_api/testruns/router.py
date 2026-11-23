"""Test runs endpoint (E13.6). FDE portal.

* `GET W/sub-skills/{sub_id}/test-runs`: the Sub-Skill's Promptfoo runs, newest first
  (`TestRunsResponse`); empty before any. 404 for another tenant's, an unassigned project's or
  another Workflow's Sub-Skill.
* `GET W/sub-skills/{sub_id}/test-runs/{run_id}/traces`: the run's harness traces, one per case
  (`TestRunTraces`, E13.7). 404 as above, and for a run of another Sub-Skill.
"""

from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sbam_contracts.harness import TestRunTraces
from sbam_contracts.promptfoo import TestRunsResponse
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, fde
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions
from sbam_api.projects.guard import active_project
from sbam_api.storage.base import StorageBackend
from sbam_api.storage.router import backend
from sbam_api.testruns import service

router = APIRouter(tags=["testruns"])

W = "/projects/{project_id}/workflows/{workflow_id}"
Project = Annotated[UUID, Depends(active_project)]
User = Annotated[CurrentUser, Depends(fde)]


def db(request: Request) -> Iterator[Session]:
    """The request's one session (#670): shared with the auth path, closed when the request ends."""
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]
Storage = Annotated[StorageBackend, Depends(backend)]


@router.get(W + "/sub-skills/{sub_id}/test-runs")
def get_test_runs(
    project_id: Project, workflow_id: UUID, sub_id: UUID, user: User, session: Db
) -> TestRunsResponse:
    return service.list_runs(session, user.context(project_id), workflow_id, sub_id)


@router.get(W + "/sub-skills/{sub_id}/test-runs/{run_id}/traces")
def get_test_run_traces(
    project_id: Project,
    workflow_id: UUID,
    sub_id: UUID,
    run_id: UUID,
    user: User,
    session: Db,
    storage: Storage,
) -> TestRunTraces:
    return service.run_traces(
        session, storage, user.context(project_id), workflow_id, sub_id, run_id
    )
