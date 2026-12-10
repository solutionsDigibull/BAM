"""Projects API (E3.1): admin CRUD + archive under `/admin/projects`, and the FDE's `/projects`.
Members (E2.4): `GET/PUT /admin/projects/{id}/members`. Goal (#720): `GET/PUT /projects/{id}/goal`.
"""

import uuid
from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response
from sbam_contracts.api import Page
from sbam_contracts.projects import Project as ProjectOut
from sbam_contracts.projects import (
    ProjectCreate,
    ProjectGoalOut,
    ProjectGoalPut,
    ProjectMembers,
    ProjectMembersPut,
    ProjectPatch,
    goal_isatvon,
)
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, admin, fde
from sbam_api.core.conventions import etag
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions
from sbam_api.identity.models import User
from sbam_api.identity.router import tenant_user
from sbam_api.projects import service
from sbam_api.projects.guard import active_project
from sbam_api.projects.models import Project

router = APIRouter(tags=["projects"])

Admin = Annotated[CurrentUser, Depends(admin)]
Fde = Annotated[CurrentUser, Depends(fde)]
FdeProject = Annotated[uuid.UUID, Depends(active_project)]  # assigned FDE; archived: writes 409


def db(request: Request) -> Iterator[Session]:
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]


def _secret(request: Request) -> bytes:
    return bytes(request.app.state.settings.cursor_secret.get_secret_value().encode())


def _out(project: Project, response: Response | None = None) -> ProjectOut:
    if response is not None:
        response.headers["ETag"] = etag(project.row_version)
    return ProjectOut.model_validate(
        {
            **{c: getattr(project, c) for c in ProjectOut.model_fields if c != "pipeline_state"},
            "pipeline_state": project.state,
        }
    )


@router.post("/admin/projects", status_code=201)
def create_project(
    body: ProjectCreate,
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ProjectOut:
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        return _out(service.create(session, user, body), response)
    from sbam_api.projects import joined  # lazy: joined pulls the identity guards (import cycle)

    created = joined.create_via_runtime(runtime, user, body, idempotency_key)
    return _out(service.get(session, user, created), response)


@router.get("/admin/projects")
def list_projects(
    user: Admin,
    session: Db,
    request: Request,
    limit: str | None = None,
    cursor: str | None = None,
) -> Page[ProjectOut]:
    """`?limit=1..100 (25)&cursor=`."""
    rows, next_cursor = service.list_all(
        session, user, _secret(request), limit=limit, cursor=cursor
    )
    return Page[ProjectOut](items=[_out(p) for p in rows], next_cursor=next_cursor)


@router.get("/admin/projects/{project_id}")
def get_project(project_id: uuid.UUID, user: Admin, session: Db, response: Response) -> ProjectOut:
    return _out(service.get(session, user, project_id), response)


@router.patch("/admin/projects/{project_id}")
def patch_project(
    project_id: uuid.UUID,
    body: ProjectPatch,
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ProjectOut:
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.projects import joined  # lazy: import cycle

        done = joined.update_via_runtime(runtime, user, project_id, body, if_match, idempotency_key)
        return _out(service.get(session, user, done), response)
    return _out(service.update(session, user, project_id, body, if_match), response)


@router.post("/admin/projects/{project_id}/archive")
def archive_project(
    project_id: uuid.UUID,
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ProjectOut:
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.projects import joined  # lazy: import cycle

        done = joined.archive_via_runtime(runtime, user, project_id, idempotency_key)
        return _out(service.get(session, user, done), response)
    return _out(service.archive(session, user, project_id), response)


def _members(project_id: uuid.UUID, users: list[User]) -> ProjectMembers:
    return ProjectMembers(project_id=project_id, members=[tenant_user(u) for u in users])


@router.get("/admin/projects/{project_id}/members")
def get_members(project_id: uuid.UUID, user: Admin, session: Db) -> ProjectMembers:
    return _members(project_id, service.members(session, user, project_id))


@router.put("/admin/projects/{project_id}/members")
def put_members(
    project_id: uuid.UUID,
    body: ProjectMembersPut,
    user: Admin,
    session: Db,
    request: Request,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ProjectMembers:
    invalidate = request.app.state.auth.state_cache.invalidate  # A-12: an assignment changed
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.projects import joined  # lazy: import cycle

        users = joined.set_members_via_runtime(
            runtime, user, project_id, body, idempotency_key, invalidate
        )
        return _members(project_id, users)
    return _members(
        project_id, service.set_members(session, user, project_id, body, invalidate=invalidate)
    )


def _goal(project: Project, response: Response) -> ProjectGoalOut:
    response.headers["ETag"] = etag(project.row_version)
    return ProjectGoalOut(
        project_id=project.id, goal=project.goal, isatvon=goal_isatvon(project.goal)
    )


@router.get("/projects/{project_id}/goal")
def get_goal(project_id: FdeProject, user: Fde, session: Db, response: Response) -> ProjectGoalOut:
    """The FDE's goal for the project (#720); `goal` is null before one is set."""
    return _goal(service.get(session, user, project_id), response)


@router.put("/projects/{project_id}/goal")
def put_goal(
    project_id: FdeProject,
    body: ProjectGoalPut,
    user: Fde,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ProjectGoalOut:
    """Set (or, with null, clear) the goal. `If-Match` is the project's ETag."""
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.projects import joined  # lazy: import cycle

        done = joined.set_goal_via_runtime(
            runtime, user, project_id, body, if_match, idempotency_key
        )
        return _goal(service.get(session, user, done), response)
    return _goal(service.set_goal(session, user, project_id, body, if_match), response)


@router.get("/projects")
def my_projects(
    user: Annotated[CurrentUser, Depends(fde)],
    session: Db,
    request: Request,
    limit: str | None = None,
    cursor: str | None = None,
) -> Page[ProjectOut]:
    """`?limit=1..100 (25)&cursor=`."""
    rows, next_cursor = service.list_assigned(
        session, user, _secret(request), limit=limit, cursor=cursor
    )
    return Page[ProjectOut](items=[_out(p) for p in rows], next_cursor=next_cursor)
