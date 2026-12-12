# ruff: noqa: E501
"""`assistant_threads`: one FDE's assistant chat for one project, so it follows the account to every
device. Private to its user: the repository filters by tenant, project and `user_id`."""

import uuid
from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Index, String, UniqueConstraint, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, ProjectOwned, scoped_fk

Json = JSON().with_variant(JSONB(), "postgresql")


class AssistantThread(ProjectOwned, Base):
    __tablename__ = "assistant_threads"
    # one thread per user and project; two first saves racing fail here
    __table_args__ = (
        UniqueConstraint("tenant_id", "project_id", "user_id"),
        CheckConstraint("visibility = 'PRIVATE'", name="visibility_private"),
        CheckConstraint("owner_user_id = user_id", name="owner_is_user"),
        Index("ix_assistant_threads_membership_id", "membership_id"),
        scoped_fk("assistant_threads", "user_id", "users", project=False),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    # Lineage (C4b): private to its owner, and bound to the assignment it was written under. Unassigning deletes the
    # `project_members` row and the FK retires `membership_id` (NULL); a thread not bound to the CURRENT assignment is stale.
    visibility: Mapped[str] = mapped_column(String(16), default="PRIVATE", server_default="PRIVATE")
    owner_user_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    membership_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("project_members.id", ondelete="SET NULL")
    )
    messages: Mapped[list[dict[str, Any]]] = mapped_column(Json)
