"""`tenant_system_settings` (#1235): one row per tenant that saved its own settings table.

A tenant without a row gets `DEFAULT_SYSTEM_SETTINGS` (the wireframe's 8 rows), so nothing is
seeded. `rows` is a `SystemSettings` as JSON, validated before it is written and when it is read.
"""

from typing import Any

from sqlalchemy import JSON, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, TenantOwned

Json = JSON().with_variant(JSONB(), "postgresql")


class TenantSystemSettings(TenantOwned, Base):
    __tablename__ = "tenant_system_settings"
    __table_args__ = (UniqueConstraint("tenant_id"),)  # one row per tenant; a race fails here

    rows: Mapped[list[dict[str, Any]]] = mapped_column(Json)
