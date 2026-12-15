"""Tenant-scoped project queries (E3.1) and project members (E2.4)."""

import uuid
from collections.abc import Callable, Iterable

from sbam_contracts.projects import ProjectStatus
from sqlalchemy import Select, delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from sbam_api.core.request_session import request_scoped
from sbam_api.db.repository import TenantContext, TenantScopedRepository
from sbam_api.projects.models import Project, ProjectMember
from sbam_api.state_machine.repository import StatefulRepository


class ProjectRepository(StatefulRepository):
    model = Project

    def name_taken(self, name: str, exclude: uuid.UUID | None = None) -> bool:
        """Case-insensitive, in the caller's tenant (the contract already trimmed `name`)."""
        query = self._scoped(include_deleted=True).where(func.lower(Project.name) == name.lower())
        if exclude is not None:
            query = query.where(Project.id != exclude)
        return self.session.scalars(query.limit(1)).first() is not None

    def lock_query(self, project_id: uuid.UUID) -> Select[tuple[Project]]:
        return self._scoped().where(Project.id == project_id).with_for_update(key_share=True)

    def get_for_update(self, id: uuid.UUID) -> Project | None:
        """The project, row locked FOR NO KEY UPDATE to the end of the transaction (#1544).

        Not FOR UPDATE: the rows that reference a project (`temporal_runs`, ... since the lineage
        foreign keys, 0090) take FOR KEY SHARE on it when they are inserted, and FOR UPDATE blocks
        that. A start route holds this lock across the Temporal call while `start_run` writes the
        run row on the request's other connection, so it timed out on its own lock and the start
        answered 409 after the run had begun. A project transition or archive never changes a key.
        It still waits for FOR SHARE writers (`get_shared`) and other lockers, and they for it."""
        return self.session.scalars(self.lock_query(id)).one_or_none()

    def get_shared(self, project_id: uuid.UUID) -> Project | None:
        """The project, row locked FOR SHARE to the end of the transaction: an archive (which takes
        the row lock) waits for in-flight writers, and a later writer sees ARCHIVED."""
        query = self._scoped().where(Project.id == project_id).with_for_update(read=True)
        return self.session.scalars(query).one_or_none()

    def page(self, after: uuid.UUID | None, limit: int) -> list[Project]:
        """The tenant's projects, oldest first, after the previous page's last id; `limit + 1`
        rows say another page exists."""
        return self._page(self._scoped(), after, limit)

    def active_page(
        self, ids: Iterable[uuid.UUID], after: uuid.UUID | None, limit: int
    ) -> list[Project]:
        """The ACTIVE projects among `ids` (an FDE's assignments), as `page`."""
        query = self._scoped().where(
            Project.id.in_(list(ids)), Project.status == ProjectStatus.ACTIVE.value
        )
        return self._page(query, after, limit)

    def _page(
        self, query: Select[tuple[Project]], after: uuid.UUID | None, limit: int
    ) -> list[Project]:
        if after is not None:
            query = query.where(Project.id > after)
        return list(self.session.scalars(query.order_by(Project.id).limit(limit + 1)))


class MemberRepository(TenantScopedRepository[ProjectMember]):
    model = ProjectMember

    def user_ids(self, project_id: uuid.UUID) -> set[uuid.UUID]:
        query = self._scoped().where(ProjectMember.project_id == project_id)
        return {m.user_id for m in self.session.scalars(query)}

    def member_id(self, project_id: uuid.UUID, user_id: uuid.UUID) -> uuid.UUID | None:
        """The id of this user's CURRENT assignment row (a later assignment has a new id)."""
        query = self._scoped().where(
            ProjectMember.project_id == project_id, ProjectMember.user_id == user_id
        )
        row = self.session.scalars(query).first()
        return None if row is None else row.id

    def assigned_locked(self, project_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """Is this user a member right now? Row locked FOR SHARE to the end of the transaction."""
        query = (
            self._scoped()
            .where(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id)
            .with_for_update(read=True)
        )
        return self.session.scalars(query).first() is not None

    def projects_of(self, user_id: uuid.UUID) -> frozenset[uuid.UUID]:
        query = select(ProjectMember.project_id).where(
            ProjectMember.tenant_id == self.ctx.tenant_id, ProjectMember.user_id == user_id
        )
        return frozenset(self.session.scalars(query))

    def remove(self, project_id: uuid.UUID, user_ids: Iterable[uuid.UUID]) -> None:
        self.session.execute(
            delete(ProjectMember).where(
                ProjectMember.tenant_id == self.ctx.tenant_id,
                ProjectMember.project_id == project_id,
                ProjectMember.user_id.in_(list(user_ids)),
            )
        )


class SqlMemberships:
    """`core.auth.MembershipLookup` from `project_members`. It is read on every FDE request, so an
    unassigned FDE gets 404 on their very next call."""

    def __init__(self, sessions: Callable[[], sessionmaker[Session]]) -> None:
        self.sessions = sessions

    def assigned_projects(self, tenant_id: uuid.UUID, user_id: uuid.UUID) -> frozenset[uuid.UUID]:
        with request_scoped(self.sessions()) as session:
            return MemberRepository(session, TenantContext(tenant_id)).projects_of(user_id)
