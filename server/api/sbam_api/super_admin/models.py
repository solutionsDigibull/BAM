"""`super_admin_grants` (ADR 0049): the Keycloak subjects allowed to use super-admin routes.

Platform data, not a tenant's (like `tenants`): no `tenant_id`. A subject with a row here, and
only that subject, passes `super_admin()`, whatever its token says; removing the row denies the
next request. The runtime role `sbam_app` can only read it (see the migration): the API cannot
grant itself access.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.core.ids import uuid7
from sbam_api.db.base import Base, utcnow


class SuperAdminGrant(Base):
    __tablename__ = "super_admin_grants"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    keycloak_sub: Mapped[str] = mapped_column(String(64), unique=True)  # the token's `sub`
    granted_by: Mapped[str] = mapped_column(String(255))  # who inserted the row
    note: Mapped[str | None] = mapped_column(String(255))
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
