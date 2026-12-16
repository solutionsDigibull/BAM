"""Queries for erasing one tenant membership (audit R8). Operator tool only, never on a request."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from sbam_api.email.models import EmailOutbox
from sbam_api.identity.models import User
from sbam_api.invitations.models import Invitation
from sbam_api.projects.models import ProjectMember


def lock_user(session: Session, tenant_id: uuid.UUID, user_id: uuid.UUID) -> User | None:
    return session.scalar(
        select(User).where(User.tenant_id == tenant_id, User.id == user_id).with_for_update()
    )


def other_live_memberships(session: Session, keycloak_sub: str, tenant_id: uuid.UUID) -> int:
    """The same account's still-existing memberships in OTHER tenants."""
    return int(
        session.scalar(
            select(func.count())
            .select_from(User)
            .where(
                User.keycloak_sub == keycloak_sub,
                User.tenant_id != tenant_id,
                User.deleted_at.is_(None),
            )
        )
        or 0
    )


def remove_project_assignments(session: Session, tenant_id: uuid.UUID, user_id: uuid.UUID) -> int:
    result = session.execute(
        delete(ProjectMember).where(
            ProjectMember.tenant_id == tenant_id, ProjectMember.user_id == user_id
        )
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def scrub_invitations(
    session: Session, tenant_id: uuid.UUID, email: str, replacement: str, at: datetime
) -> int:
    result = session.execute(
        update(Invitation)
        .where(Invitation.tenant_id == tenant_id, func.lower(Invitation.email) == email.lower())
        .values(email=replacement, deleted_at=at)
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def scrub_outbox(
    session: Session, tenant_id: uuid.UUID, email: str, replacement: str, at: datetime
) -> int:
    result = session.execute(
        update(EmailOutbox)
        .where(
            EmailOutbox.tenant_id == tenant_id,
            func.lower(EmailOutbox.to_email) == email.lower(),
            EmailOutbox.legal_hold.is_(
                False
            ),  # a legal hold OVERRIDES erasure (erasure contract, legal holds)
        )
        .values(
            to_email=replacement,
            subject="[erased]",
            context=None,
            rendered_body=None,
            deleted_at=at,
        )
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
