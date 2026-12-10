"""Private finance-authority ingress. No raw facts are exposed to tenant application roles."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.core.ids import uuid7
from sbam_api.db.base import Base, utcnow

Json = JSON().with_variant(JSONB(), "postgresql")


class MeteringProducer(Base):
    __tablename__ = "metering_producers"
    __table_args__ = (UniqueConstraint("source_system", "account_ref", "stream_name"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    source_system: Mapped[str] = mapped_column(String(96))
    account_ref: Mapped[str] = mapped_column(String(160))
    stream_name: Mapped[str] = mapped_column(String(96))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class PhysicalFact:
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    producer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("metering_producers.id", ondelete="RESTRICT")
    )
    source_generation: Mapped[str] = mapped_column(String(128))
    external_event_key: Mapped[str] = mapped_column(String(512))
    revision: Mapped[int] = mapped_column(Integer)
    identity_digest: Mapped[str] = mapped_column(String(71))
    fingerprint: Mapped[str] = mapped_column(String(71))
    payload: Mapped[dict[str, Any]] = mapped_column(Json)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class UsageObservation(PhysicalFact, Base):
    __tablename__ = "usage_observations"
    __table_args__ = (
        UniqueConstraint("producer_id", "source_generation", "external_event_key", "revision"),
        UniqueConstraint("identity_digest"),
        CheckConstraint("revision BETWEEN 0 AND 2147483647", name="revision_valid"),
        ForeignKeyConstraint(
            ["id"],
            ["metering_outbox.accepted_id"],
            name="fk_usage_observations_outbox",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
        Index("ix_usage_observations_tenant_received", "tenant_id", "received_at", "id"),
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="RESTRICT")
    )
    attempt_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    source_observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UsageConflict(PhysicalFact, Base):
    __tablename__ = "usage_conflicts"
    __table_args__ = (
        UniqueConstraint(
            "producer_id",
            "source_generation",
            "external_event_key",
            "revision",
            "fingerprint",
            "reason",
        ),
        CheckConstraint("revision BETWEEN 0 AND 2147483647", name="revision_valid"),
        CheckConstraint(
            "reason IN "
            "('ATTRIBUTION_UNKNOWN','ATTRIBUTION_MISMATCH','PAYLOAD_CONFLICT','IDENTITY"
            "_COLLISION')",
            name="reason_valid",
        ),
        ForeignKeyConstraint(
            ["id"],
            ["metering_outbox.conflict_id"],
            name="fk_usage_conflicts_outbox",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    claimed_tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    accepted_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("usage_observations.id", ondelete="RESTRICT")
    )
    reason: Mapped[str] = mapped_column(String(32))


class MeteringOutbox(Base):
    __tablename__ = "metering_outbox"
    __table_args__ = (
        CheckConstraint(
            "(accepted_id IS NOT NULL AND conflict_id IS NULL AND "
            "kind='OBSERVATION_ACCEPTED') OR (accepted_id IS NULL AND conflict_id IS "
            "NOT NULL AND kind='OBSERVATION_QUARANTINED')",
            name="exactly_one_fact",
        ),
        CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    accepted_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("usage_observations.id", ondelete="RESTRICT"), unique=True
    )
    conflict_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("usage_conflicts.id", ondelete="RESTRICT"), unique=True
    )
    kind: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
