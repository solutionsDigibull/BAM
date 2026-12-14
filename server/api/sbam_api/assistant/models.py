"""`assistant_threads`: one FDE's assistant chat for one project, so it follows the account to every
device. Private to its user: the repository filters by tenant, project and `user_id`."""

import uuid
from typing import Any

from sqlalchemy import JSON, UniqueConstraint, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, ProjectOwned, scoped_fk

Json = JSON().with_variant(JSONB(), "postgresql")


class AssistantThread(ProjectOwned, Base):
    __tablename__ = "assistant_threads"
    # one thread per user and project; two first saves racing fail here
    __table_args__ = (
        UniqueConstraint("tenant_id", "project_id", "user_id"),
        scoped_fk("assistant_threads", "user_id", "users", project=False),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    messages: Mapped[list[dict[str, Any]]] = mapped_column(Json)
