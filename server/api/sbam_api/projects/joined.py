# ruff: noqa: E501
"""Projects writers on the joined customer command (objective #3). Not mounted by default: a route
uses these only when `app.state.joined_commands` is set (see `identity/joined_runtime.py`)."""

import uuid
from collections.abc import Callable

from sbam_contracts.projects import ProjectCreate, ProjectGoalPut, ProjectMembersPut, ProjectPatch
from sbam_contracts.state_machines import Actor
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import not_found
from sbam_api.core.joined_command import run_joined
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.models import User
from sbam_api.identity.repository import UserRepository
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects import service
from sbam_api.projects.models import Project
from sbam_api.projects.repository import MemberRepository, ProjectRepository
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


def set_members_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: ProjectMembersPut,
    key: str | None,
    invalidate: Callable[[str], None] | None = None,
) -> list[User]:
    """Membership change under the joined command. Cross-principal guard: the assigned users are locked
    FOR SHARE in ONE id-ordered statement AFTER the project and the actor (approved order, no upgrade, so
    two admins editing each other cannot deadlock). Removal needs no separate revocation: a FDE's project
    command re-reads its membership under lock, and the state cache is invalidated post-commit."""

    def business(session: Session) -> tuple[list[User], set[uuid.UUID], list[str]]:
        UserRepository(session, user.context()).lock_shared(body.user_ids)
        found, changed = service.apply_set_members(session, user, project_id, body)
        subs = [
            u.keycloak_sub for u in UserRepository(session, user.context()).among(changed).values()
        ]
        return service._sorted(found.values()), changed, subs

    users, changed, subs = run_joined(
        runtime,
        user,
        business,
        command="project_members",
        payload=[str(project_id), sorted(map(str, body.user_ids))],
        key=key,
    )
    if invalidate is not None and changed:
        for sub in subs:
            invalidate(sub)
    return users


def require_assigned_fde(session: Session, user: CurrentUser, project_id: uuid.UUID) -> None:
    """FDE writers run on the tenant-context lease (the admission creates no per-project lease), so the
    assignment is re-verified HERE under a FOR SHARE row lock, in the same transaction as the write.
    """
    if not MemberRepository(session, user.context()).assigned_locked(project_id, user.user_id):
        raise not_found()


def require_fde_active(session: Session, user: CurrentUser, project_id: uuid.UUID) -> None:
    """In-transaction guard for FDE project writers on the joined command (the route's `active_project`
    runs outside it). Lock order, no upgrade: member FOR SHARE, then project FOR SHARE (the same
    order `set_goal` takes, and an archive waits for us). Not assigned or no such project: 404;
    archived: 409."""
    require_assigned_fde(session, user, project_id)
    project = ProjectRepository(session, user.context()).get_shared(project_id)
    if project is None:
        raise not_found()
    service.require_active(project)


def set_goal_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: ProjectGoalPut,
    if_match: str | None,
    key: str | None,
) -> uuid.UUID:
    def business(session: Session) -> uuid.UUID:
        # Tenant-context lease (the admission creates no per-project lease): the FDE's assignment is
        # re-verified HERE under a row lock in the same transaction, never trusted from the route.
        member = MemberRepository(session, user.context()).assigned_locked(project_id, user.user_id)
        if not member:
            raise not_found()
        return service.apply_set_goal(session, user, project_id, body, if_match).id

    return run_joined(
        runtime,
        user,
        business,
        command="project_goal",
        payload=[str(project_id), body.goal, if_match],
        key=key,
        role=SessionRole.FDE,
    )
