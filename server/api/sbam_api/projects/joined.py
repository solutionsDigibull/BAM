"""Projects writers on the joined customer command (objective #3). Not mounted by default: a route
uses these only when `app.state.joined_commands` is set (see `identity/joined_runtime.py`)."""

import uuid

from sbam_contracts.projects import ProjectCreate, ProjectPatch
from sbam_contracts.state_machines import Actor
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.projects import service
from sbam_api.projects.models import Project
from sbam_api.projects.repository import ProjectRepository
from sbam_api.state_machine import apply_create


def create_via_runtime(
    runtime: JoinedCommandRuntime, user: CurrentUser, body: ProjectCreate, key: str | None
) -> uuid.UUID:
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> uuid.UUID:
        if ProjectRepository(session, user.context()).name_taken(body.name):
            raise service.duplicate_name()
        project = Project(**body.model_dump(), created_by=user.keycloak_sub)
        apply_create(
            session,
            user.context(),
            project,
            event="create_project",
            actor=Actor.ADMIN,
            actor_id=str(user.user_id),
            correlation_id=operation,
        )
        service._audit(
            session,
            user,
            "PROJECT_CREATED",
            project,
            None,
            service._fields(project, service.FIELDS),
        )
        session.flush()
        return project.id

    return run_joined(
        runtime,
        user,
        business,
        command="project_create",
        payload=body.model_dump(mode="json"),
        key=operation,
    )


def update_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: ProjectPatch,
    if_match: str | None,
    key: str | None,
) -> uuid.UUID:
    def business(session: Session) -> uuid.UUID:
        return service.apply_update(session, user, project_id, body, if_match).id

    return run_joined(
        runtime,
        user,
        business,
        command="project_update",
        payload=[str(project_id), body.model_dump(mode="json", exclude_unset=True), if_match],
        key=key,
    )


def archive_via_runtime(
    runtime: JoinedCommandRuntime, user: CurrentUser, project_id: uuid.UUID, key: str | None
) -> uuid.UUID:
    def business(session: Session) -> uuid.UUID:
        return service.apply_archive(session, user, project_id).id

    return run_joined(
        runtime, user, business, command="project_archive", payload=str(project_id), key=key
    )
