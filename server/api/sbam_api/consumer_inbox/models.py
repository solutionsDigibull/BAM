"""Tenant-local receipts; physical source uniqueness deliberately excludes attribution."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.core.ids import uuid7
from sbam_api.db.base import Base, utcnow


class ConsumerReceipt(Base):
    __tablename__ = "consumer_receipts"
    __table_args__ = (
        UniqueConstraint("consumer_id", "source_identity", name="uq_consumer_receipt_source"),
        CheckConstraint(
            "(state='PENDING' AND effect_sha256 IS NULL) OR "
            "(state='APPLIED' AND effect_sha256 IS NOT NULL)",
            name="effect_state",
        ),
        Index("ix_consumer_receipts_tenant_id_created_at", "tenant_id", "created_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    consumer_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    source_identity: Mapped[str] = mapped_column(String(71))
    source_fingerprint: Mapped[str] = mapped_column(String(71))
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="RESTRICT")
    )
    state: Mapped[str] = mapped_column(String(16))
    effect_sha256: Mapped[str | None] = mapped_column(String(71))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class ConsumerConflict(Base):
    __tablename__ = "consumer_conflicts"
    __table_args__ = (
        UniqueConstraint(
            "receipt_id", "tenant_id", "source_fingerprint", name="uq_consumer_conflict_replay"
        ),
        Index("ix_consumer_conflicts_tenant_id_created_at", "tenant_id", "created_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    receipt_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("consumer_receipts.id", ondelete="RESTRICT")
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="RESTRICT")
    )
    source_fingerprint: Mapped[str] = mapped_column(String(71))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
