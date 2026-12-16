"""Admin projects (TD §8.3, E3.1). The router only maps HTTP onto these.

* The tenant comes from the caller's token (`user.context()`), never from the body; another tenant's
  project is a 404 like a missing one.
* A project is created through the state-machine service (`create_project` -> IDLE), which writes
  the state's audit row; PROJECT_CREATED / UPDATED / ARCHIVED rows carry the field diff.
* Names are unique per tenant ignoring case. The pre-check gives the friendly answer; the unique
  index decides a race (IntegrityError -> 409 DUPLICATE_NAME).
* Archive locks the row (SELECT … FOR UPDATE), so a pipeline transition waits for it or wins first.
* Members (E2.4): PUT replaces the set under the same row lock. Every id must be an ACTIVE sbam-fde
  of the tenant; each bad one is a 422 error on `user_ids.<i>` (another tenant's user looks
  missing). PROJECT_MEMBERS_CHANGED carries the ids before and after.
* Goal (#720): the one project field an assigned FDE writes. PROJECT_GOAL_SET carries the goal
  before and after.
"""

import uuid
from collections.abc import Callable
from typing import Any

from sbam_contracts.api import ErrorCode, FieldError
from sbam_contracts.identity import UserStatus
from sbam_contracts.projects import (
    ProjectCreate,
    ProjectGoalPut,
    ProjectMembersPut,
    ProjectPatch,
    ProjectStatus,
)
from sbam_contracts.state_machines import Actor
from sbam_contracts.state_machines import ProjectPipelineState as P
from sbam_contracts.state_machines import WorkflowState as W
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.core.auth import ROLE_FDE, CurrentUser
from sbam_api.core.conventions import ApiError, check_if_match, not_found
from sbam_api.core.logging import correlation_id_var
from sbam_api.core.request_session import request_guard_users
from sbam_api.identity import paging
from sbam_api.identity.models import User
from sbam_api.identity.repository import UserRepository
from sbam_api.projects.models import Project, ProjectMember
from sbam_api.projects.repository import MemberRepository, ProjectRepository
from sbam_api.state_machine import apply_create

FIELDS = ("name", "client_name", "description", "context_notes", "allow_restricted", "domain_tags")

# Nothing is running in these states, unless a Workflow is (BUSY_WORKFLOW).
ARCHIVABLE = frozenset(
    {
        P.IDLE,
        P.INGESTION_FAILED,
        P.KNOWLEDGE_FAILED,
        P.SOW_GENERATION_FAILED,
        P.SOW_REVIEW,
        P.WORKFLOW_CREATED,
        P.CANCELLED,
    }
)
BUSY_WORKFLOW = frozenset({W.BUILDING.value, W.CERTIFYING.value})


def duplicate_name() -> ApiError:
    return ApiError(409, ErrorCode.DUPLICATE_NAME, "A project with this name already exists")


def project_archived() -> ApiError:
    return ApiError(409, ErrorCode.PROJECT_ARCHIVED, "This project is archived and read-only")


def pipeline_running() -> ApiError:
    return ApiError(409, ErrorCode.PIPELINE_RUNNING, "The project pipeline is running")


def require_active(project: Project) -> Project:
    """For writes on a project (FDE routes too): an archived project answers 409."""
    if project.status == ProjectStatus.ARCHIVED:
        raise project_archived()
    return project


def _repo(session: Session, user: CurrentUser) -> ProjectRepository:
    return ProjectRepository(session, user.context())


def get(session: Session, user: CurrentUser, project_id: uuid.UUID) -> Project:
    project: Project | None = _repo(session, user).get(project_id)
    if project is None:
        raise not_found()
    return project


def list_all(
    session: Session, user: CurrentUser, secret: bytes, *, limit: str | None, cursor: str | None
) -> tuple[list[Project], str | None]:
    """One page of the tenant's projects, oldest first, and the cursor of the next (or None)."""
    scope = f"projects:{user.tenant_id}"
    size, after = paging.read_page(cursor, limit, scope, secret)
    return paging.cut(_repo(session, user).page(after, size), size, scope, secret)


def list_assigned(
    session: Session, user: CurrentUser, secret: bytes, *, limit: str | None, cursor: str | None
) -> tuple[list[Project], str | None]:
    """FDE `/projects`: assigned and ACTIVE only (an archived project disappears), paged. The
    cursor is signed for this tenant and this FDE."""
    scope = f"my-projects:{user.tenant_id}:{user.keycloak_sub}"
    size, after = paging.read_page(cursor, limit, scope, secret)
    rows = _repo(session, user).active_page(user.assigned_project_ids, after, size)
    return paging.cut(rows, size, scope, secret)


def create(session: Session, user: CurrentUser, body: ProjectCreate) -> Project:
    ctx = user.context()
    if ProjectRepository(session, ctx).name_taken(body.name):
        raise duplicate_name()
    project = Project(**body.model_dump(), created_by=user.keycloak_sub)
    try:
        apply_create(
            session,
            ctx,
            project,
            event="create_project",
            actor=Actor.ADMIN,
            actor_id=str(user.user_id),
            correlation_id=_correlation(),
        )
        _audit(session, user, "PROJECT_CREATED", project, None, _fields(project, FIELDS))
        session.commit()
    except IntegrityError:  # lost the race on the unique name
        session.rollback()
        raise duplicate_name() from None
    return project


def update(
    session: Session,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: ProjectPatch,
    if_match: str | None,
) -> Project:
    try:
        project = apply_update(session, user, project_id, body, if_match)
        session.commit()
    except IntegrityError:
        session.rollback()
        raise duplicate_name() from None
    return project


def apply_update(
    session: Session,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: ProjectPatch,
    if_match: str | None,
) -> Project:
    """The change and its audit row, NO commit (the caller's transaction owns it)."""
    repo = _repo(session, user)
    project: Project | None = repo.get(project_id)
    if project is None:
        raise not_found()
    check_if_match(if_match, project.row_version)
    require_active(project)
    changes = {
        k: v for k, v in body.model_dump(exclude_unset=True).items() if getattr(project, k) != v
    }
    if not changes:
        return project
    if "name" in changes and repo.name_taken(changes["name"], exclude=project.id):
        raise duplicate_name()
    before = _fields(project, changes)
    for column, value in changes.items():
        setattr(project, column, value)
    repo.update(project, project.row_version)  # concurrent writer since load -> 412
    # ponytail: a context_notes change is in this diff; the knowledge module marks its
    # context outdated from it once knowledge versions exist.
    _audit(session, user, "PROJECT_UPDATED", project, before, _fields(project, changes))
    return project


def set_goal(
    session: Session,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: ProjectGoalPut,
    if_match: str | None,
) -> Project:
    """The FDE's goal (#720): If-Match (428/412) on the project; an unchanged goal writes nothing.
    The route's `active_project` already answered 404 (not assigned) and 409 (archived)."""
    project = apply_set_goal(session, user, project_id, body, if_match)
    session.commit()
    return project


def apply_set_goal(
    session: Session,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: ProjectGoalPut,
    if_match: str | None,
) -> Project:
    """Goal change + audit row, NO commit."""
    repo = _repo(session, user)
    project: Project | None = repo.get_for_update(project_id)
    if project is None:
        raise not_found()
    check_if_match(if_match, project.row_version)
    require_active(project)
    if project.goal == body.goal:
        return project
    before = {"goal": project.goal}
    project.goal = body.goal
    repo.update(project, project.row_version)
    _audit(session, user, "PROJECT_GOAL_SET", project, before, {"goal": project.goal})
    return project


def archive(session: Session, user: CurrentUser, project_id: uuid.UUID) -> Project:
    project = apply_archive(session, user, project_id)
    session.commit()
    return project


def apply_archive(session: Session, user: CurrentUser, project_id: uuid.UUID) -> Project:
    """Archive + audit row, NO commit (the caller's transaction owns it)."""
    repo = _repo(session, user)
    project: Project | None = repo.get_for_update(project_id)
    if project is None:
        raise not_found()
    if project.status == ProjectStatus.ARCHIVED:
        return project  # archiving twice is a no-op
    if project.state not in ARCHIVABLE:
        raise pipeline_running()
    # Here, not at the top: sbam_api.workflows imports the SOW module, which imports this one.
    from sbam_api.workflows.repository import WorkflowRepository

    workflows = WorkflowRepository(session, user.context(project_id)).of_project()
    if any(w.state in BUSY_WORKFLOW for w in workflows):
        raise pipeline_running()
    project.status = ProjectStatus.ARCHIVED.value
    repo.update(project, project.row_version)
    _audit(
        session,
        user,
        "PROJECT_ARCHIVED",
        project,
        {"status": ProjectStatus.ACTIVE.value, "pipeline_state": project.state},
        {"status": project.status},
    )
    return project


def members(session: Session, user: CurrentUser, project_id: uuid.UUID) -> list[User]:
    get(session, user, project_id)  # 404 for a missing or other-tenant project
    ids = MemberRepository(session, user.context()).user_ids(project_id)
    return _sorted(UserRepository(session, user.context()).among(ids).values())


def set_members(
    session: Session,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: ProjectMembersPut,
    invalidate: Callable[[str], None] | None = None,
) -> list[User]:
    """`invalidate(keycloak_sub)` is called for every user added or removed once the change
    commits (#670); an unassigned user is the case that matters."""
    found, changed = apply_set_members(session, user, project_id, body)
    if changed:
        session.commit()
        if invalidate is not None:
            for row in UserRepository(session, user.context()).among(changed).values():
                invalidate(row.keycloak_sub)
    return _sorted(found.values())


def apply_set_members(
    session: Session, user: CurrentUser, project_id: uuid.UUID, body: ProjectMembersPut
) -> tuple[dict[uuid.UUID, User], set[uuid.UUID]]:
    """Membership change + audit row, NO commit. Returns (found users, added/removed user ids)."""
    ctx = user.context()
    request_guard_users(*body.user_ids)  # M5: assigned users are locked (sorted) after the project
    project: Project | None = _repo(session, user).get_for_update(project_id)
    if project is None:
        raise not_found()
    require_active(project)
    found = UserRepository(session, ctx).among(body.user_ids)
    errors = [
        FieldError(path=f"user_ids.{i}", message="not an active FDE of this tenant")
        for i, uid in enumerate(body.user_ids)
        if not _assignable(found.get(uid))
    ]
    if errors:
        raise ApiError(
            422, ErrorCode.VALIDATION_ERROR, "Only active FDEs can be assigned", errors=errors
        )
    repo = MemberRepository(session, ctx)
    before, after = repo.user_ids(project.id), set(body.user_ids)
    if before != after:
        repo.remove(project.id, before - after)
        for uid in sorted(after - before):
            member = ProjectMember(project_id=project.id, user_id=uid, created_by=user.keycloak_sub)
            repo.add(member)
        _audit(
            session,
            user,
            "PROJECT_MEMBERS_CHANGED",
            project,
            {"user_ids": sorted(map(str, before))},
            {"user_ids": sorted(map(str, after))},
        )
    return found, before ^ after


def _assignable(row: User | None) -> bool:
    return row is not None and row.status == UserStatus.ACTIVE and ROLE_FDE in row.portal_roles


def _sorted(users: Any) -> list[User]:
    return sorted(users, key=lambda u: u.id)


def _fields(project: Project, names: Any) -> dict[str, Any]:
    return {name: getattr(project, name) for name in names}


def _correlation() -> str:
    return correlation_id_var.get() or "unknown"


def _audit(
    session: Session,
    user: CurrentUser,
    action: str,
    project: Project,
    before: dict[str, Any] | None,
    after: dict[str, Any],
) -> None:
    record(
        session,
        tenant_id=project.tenant_id,
        actor_id=str(user.user_id),
        action=action,
        entity_type="project",
        entity_id=str(project.id),
        before=before,
        after=after,
        correlation_id=_correlation(),
    )
