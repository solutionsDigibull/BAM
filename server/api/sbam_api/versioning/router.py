"""Workflow version routes (#132). W is `/projects/{project_id}/workflows/{workflow_id}`.

* `GET W/versions`: the frozen versions MAJOR.0.PATCH, newest first.
* `POST W/sub-skills/{sub_skill_id}/new-version` with `Idempotency-Key`: 202, opens the next PATCH;
  409 `NOT_FROZEN` unless the Sub-Skill (and its Workflow) is FROZEN.
* `GET W/certification`, `GET W/versions/{version}`, `GET W/versions/{version}/diff/{other}` (#134):
  the certification tree, one version with its lineage, and the Sub-Skills two versions differ in.
* `POST W/patch/generate` with `Idempotency-Key` (#990): 202 with the run. Builds the open patch
  once the FDE edited and validated the reopened Sub-Skills; 409 without an open patch or while
  one of them is not VALID.

Only the assigned FDE (`active_project`): another tenant, an unassigned FDE and a missing id
are 404.
"""

from collections.abc import Iterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from sbam_contracts.runs import RunAccepted
from sbam_contracts.workflow_versions import (
    CertificationTree,
    NewVersionRequest,
    NewVersionStarted,
    VersionDiff,
    WorkflowVersionDetail,
    WorkflowVersionList,
)
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, fde
from sbam_api.core.conventions import validate_idempotency_key
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions
from sbam_api.projects.guard import active_project
from sbam_api.temporal.deps import temporal_client
from sbam_api.versioning import patch_generate, service, view

router = APIRouter(tags=["workflow-versions"])

Project = Annotated[UUID, Depends(active_project)]
User = Annotated[CurrentUser, Depends(fde)]


def db(request: Request) -> Iterator[Session]:
    """The request's one session (#670): shared with the auth path, closed when the request ends."""
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]
W = "/projects/{project_id}/workflows/{workflow_id}"


@router.get(W + "/versions")
def versions(
    project_id: Project, workflow_id: UUID, user: User, session: Db
) -> WorkflowVersionList:
    return service.list_versions(session, user, project_id, workflow_id)


@router.post(W + "/sub-skills/{sub_skill_id}/new-version", status_code=202)
def new_version(
    project_id: Project,
    workflow_id: UUID,
    sub_skill_id: UUID,
    body: NewVersionRequest,
    request: Request,
    user: User,
    session: Db,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> NewVersionStarted:
    key = validate_idempotency_key(idempotency_key)
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.versioning import joined  # lazy: import cycle

        return joined.start_patch_via_runtime(
            runtime, user, project_id, workflow_id, sub_skill_id, body, key
        )
    return service.start_patch(session, user, project_id, workflow_id, sub_skill_id, body, key)


@router.get(W + "/certification")
def certification(
    project_id: Project, workflow_id: UUID, user: User, session: Db
) -> CertificationTree:
    return view.certification_tree(session, user, project_id, workflow_id)


@router.get(W + "/versions/{version}")
def version_detail(
    project_id: Project, workflow_id: UUID, version: str, user: User, session: Db
) -> WorkflowVersionDetail:
    return view.version_detail(session, user, project_id, workflow_id, version)


@router.get(W + "/versions/{version}/diff/{other}")
def version_diff(
    project_id: Project,
    workflow_id: UUID,
    version: str,
    other: str,
    user: User,
    session: Db,
) -> VersionDiff:
    return view.version_diff(session, user, project_id, workflow_id, version, other)


@router.post(W + "/patch/generate", status_code=202, response_model=RunAccepted)
async def patch_generate_route(
    project_id: Project,
    workflow_id: UUID,
    request: Request,
    user: User,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> RunAccepted:
    key = validate_idempotency_key(idempotency_key)
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.versioning import joined  # lazy: import cycle

        return RunAccepted(
            run=await joined.patch_generate_via_runtime(
                runtime, app_sessions(request.app.state), lambda: temporal_client(request), user,
                project_id, workflow_id, key,
            )
        )  # fmt: skip
    run = await patch_generate.start(
        app_sessions(request.app.state),
        lambda: temporal_client(request),
        user,
        project_id,
        workflow_id,
        key,
    )
    return RunAccepted(run=run)
