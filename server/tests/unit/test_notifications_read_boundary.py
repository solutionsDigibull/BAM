# ruff: noqa: E501, I001
"""SF-12: a project notification is readable only while its reader would currently be a recipient."""

import uuid
from sqlalchemy.orm import Session, sessionmaker

from notifications_db import (
    ADMIN_ROLE,
    add_notification,
    add_project,
    add_user,
    notification_sessions,
)
import sbam_api.workflows.models
from sbam_api.db.repository import TenantContext
from sbam_api.notifications.repository import NotificationRepository
from sbam_api.projects.models import ProjectMember
from sbam_contracts.notifications import NotificationType
from sqlalchemy import delete

TENANT = uuid.uuid4()


def _read(sessions: sessionmaker[Session], user: uuid.UUID) -> tuple[list[uuid.UUID], int]:
    with sessions() as s:
        repo = NotificationRepository(s, TenantContext(TENANT))
        listed = repo.page(user, unread_only=False, limit=50)
        return [n.id for n in listed], repo.unread_count(user)


def test_sf12_a_former_member_or_deactivated_reader_sees_no_project_notification() -> None:
    sessions = notification_sessions()
    member, leaver, inactive = (add_user(sessions, TENANT) for _ in range(3))
    project = add_project(sessions, TENANT, members=[member, leaver, inactive])
    own = {
        u: add_notification(sessions, TENANT, u, project=project)
        for u in (member, leaver, inactive)
    }
    unscoped = add_notification(sessions, TENANT, leaver)  # no project: unaffected
    assert _read(sessions, member) == ([own[member]], 1)
    with sessions() as s:
        s.execute(delete(ProjectMember).where(ProjectMember.user_id == leaver))
        from sbam_api.identity.models import User

        s.get(User, inactive).status = "DEACTIVATED"  # type: ignore[union-attr]
        s.commit()
    assert _read(sessions, leaver) == ([unscoped], 1)  # only the project-less one remains
    assert _read(sessions, inactive) == ([], 0)
    assert _read(sessions, member) == ([own[member]], 1)
    with sessions() as s:
        assert (
            NotificationRepository(s, TenantContext(TENANT)).get_for_user(leaver, own[leaver])
            is None
        )


def test_sf12_admin_types_follow_the_admin_role_not_membership() -> None:
    sessions = notification_sessions()
    admin = add_user(sessions, TENANT, roles=(ADMIN_ROLE,))
    other = add_user(sessions, TENANT, roles=(ADMIN_ROLE,))
    project = add_project(sessions, TENANT)
    failed = add_notification(
        sessions, TENANT, admin, project=project, type=NotificationType.GENERATION_FAILED
    )
    stage = add_notification(
        sessions, TENANT, other, project=project, type=NotificationType.STAGE_COMPLETED
    )
    assert _read(sessions, admin) == ([failed], 1)  # an admin type, no membership needed
    assert _read(sessions, other) == ([], 0)  # a non-admin type for a non-member admin
    assert stage
