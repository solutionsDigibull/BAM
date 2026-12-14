"""Private economic identity, immutable actual expense postings and delivery evidence."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.core.ids import uuid7
from sbam_api.db.base import Base, utcnow

Json = JSON().with_variant(JSONB(), "postgresql")


class ProducerFinancialBinding(Base):
    __tablename__ = "producer_financial_bindings"
    producer_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("metering_producers.id", ondelete="RESTRICT"), primary_key=True
    )
    financial_account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_accounts.id", ondelete="RESTRICT")
    )
    verification_sha256: Mapped[str] = mapped_column(String(71))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class ExpenseEvent(Base):
    __tablename__ = "expense_events"
    __table_args__ = (
        UniqueConstraint("financial_account_id", "source_generation", "economic_key"),
        CheckConstraint("latest_sequence BETWEEN 1 AND 2147483647", name="sequence_valid"),
        CheckConstraint("latest_revision BETWEEN 0 AND 2147483647", name="revision_valid"),
        ForeignKeyConstraint(
            ["id", "latest_sequence", "latest_revision", "net_amount"],
            [
                "expense_postings.event_id",
                "expense_postings.sequence",
                "expense_postings.source_revision",
                "expense_postings.target_amount",
            ],
            name="fk_expense_event_latest_posting",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
        Index("ix_expense_events_tenant_created", "tenant_id", "created_at", "id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    financial_account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_accounts.id", ondelete="RESTRICT")
    )
    source_generation: Mapped[str] = mapped_column(String(128))
    economic_key: Mapped[str] = mapped_column(String(512))
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="RESTRICT")
    )
    attribution: Mapped[list[str | None]] = mapped_column(Json)
    currency: Mapped[str] = mapped_column(String(3))
    latest_sequence: Mapped[int] = mapped_column(Integer)
    latest_revision: Mapped[int] = mapped_column(Integer)
    net_amount: Mapped[Decimal] = mapped_column(Numeric(28, 12))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class ExpensePosting(Base):
    __tablename__ = "expense_postings"
    __table_args__ = (
        UniqueConstraint("event_id", "source_revision"),
        UniqueConstraint("event_id", "sequence"),
        UniqueConstraint(
            "event_id",
            "sequence",
            "source_revision",
            "target_amount",
            name="uq_expense_posting_projection",
        ),
        CheckConstraint(
            "sequence BETWEEN 1 AND 2147483647 AND source_revision BETWEEN 0 AND 2147483647",
            name="version_valid",
        ),
        CheckConstraint("before_amount + delta = target_amount", name="exact_delta"),
        CheckConstraint(
            "(kind='CREDIT' AND target_amount<=0) OR "
            "(kind IN ('REPORT','CORRECTION') AND target_amount>=0)",
            name="kind_amount_valid",
        ),
        ForeignKeyConstraint(
            ["id"],
            ["expense_outbox.posting_id"],
            name="fk_expense_posting_outbox",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("expense_events.id", ondelete="RESTRICT")
    )
    sequence: Mapped[int] = mapped_column(Integer)
    source_revision: Mapped[int] = mapped_column(Integer)
    observation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("usage_observations.id", ondelete="RESTRICT")
    )
    fingerprint: Mapped[str] = mapped_column(String(71))
    economic_evidence_sha256: Mapped[str] = mapped_column(String(71))
    verifier_version: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(16))
    before_amount: Mapped[Decimal] = mapped_column(Numeric(28, 12))
    target_amount: Mapped[Decimal] = mapped_column(Numeric(28, 12))
    delta: Mapped[Decimal] = mapped_column(Numeric(29, 12))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class ExpenseConflict(Base):
    __tablename__ = "expense_conflicts"
    __table_args__ = (
        UniqueConstraint(
            "financial_account_id",
            "source_generation",
            "economic_key",
            "source_revision",
            "fingerprint",
            "reason",
            name="uq_expense_conflict_identity",
        ),
        CheckConstraint(
            "reason IN ('STATEMENT_CONFLICT','ATTRIBUTION_MISMATCH','CURRENCY_MISMATCH',"
            "'STALE_SEQUENCE','STALE_REVISION')",
            name="reason_valid",
        ),
        ForeignKeyConstraint(
            ["id"],
            ["expense_outbox.conflict_id"],
            name="fk_expense_conflict_outbox",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    financial_account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_accounts.id", ondelete="RESTRICT")
    )
    source_generation: Mapped[str] = mapped_column(String(128))
    economic_key: Mapped[str] = mapped_column(String(512))
    source_revision: Mapped[int] = mapped_column(Integer)
    expected_sequence: Mapped[int] = mapped_column(Integer)
    observation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("usage_observations.id", ondelete="RESTRICT")
    )
    claimed_attribution: Mapped[list[str | None]] = mapped_column(Json)
    payload: Mapped[list[Any]] = mapped_column(Json)
    fingerprint: Mapped[str] = mapped_column(String(71))
    reason: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class ExpenseOutbox(Base):
    __tablename__ = "expense_outbox"
    __table_args__ = (
        CheckConstraint(
            "(posting_id IS NOT NULL AND conflict_id IS NULL AND kind='EXPENSE_POSTED') OR "
            "(posting_id IS NULL AND conflict_id IS NOT NULL AND kind='EXPENSE_QUARANTINED')",
            name="exactly_one_fact",
        ),
        CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    posting_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("expense_postings.id", ondelete="RESTRICT"), unique=True
    )
    conflict_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("expense_conflicts.id", ondelete="RESTRICT"), unique=True
    )
    kind: Mapped[str] = mapped_column(String(32))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class ExpenseReceipt(Base):
    """Many raw source reports can corroborate one posting without becoming extra expense."""

    __tablename__ = "expense_receipts"
    posting_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("expense_postings.id", ondelete="RESTRICT"), primary_key=True
    )
    observation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("usage_observations.id", ondelete="RESTRICT"), primary_key=True
    )
    observation_fingerprint: Mapped[str] = mapped_column(String(71))
    verifier_version: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
