"""Disabled owner-only account exposure projections and retained transition evidence."""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.core.ids import uuid7
from sbam_api.db.base import Base, utcnow


class FinancialBudget(Base):
    __tablename__ = "financial_budgets"
    __table_args__ = (
        UniqueConstraint("financial_account_id", "currency"),
        CheckConstraint("cap>=0 AND held>=0 AND revision>=1", name="projection_valid"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    financial_account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_accounts.id", ondelete="RESTRICT")
    )
    currency: Mapped[str] = mapped_column(String(3))
    cap: Mapped[Decimal] = mapped_column(Numeric(28, 12))
    net_expense: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    held: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    policy_sha256: Mapped[str] = mapped_column(String(71))
    revision: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class FinancialReservation(Base):
    __tablename__ = "financial_reservations"
    __table_args__ = (
        UniqueConstraint("dispatch_id"),
        CheckConstraint("amount>=0 AND revision>=1", name="amount_revision_valid"),
        CheckConstraint(
            "(state IN ('HELD','RELEASED') AND claim_id IS NULL) OR "
            "(state IN ('CLAIMED','UNCERTAIN','RESOLVED') AND claim_id IS NOT NULL)",
            name="claim_state_valid",
        ),
        Index("ix_financial_reservations_budget_state", "budget_id", "state", "id"),
        Index("ix_financial_reservations_tenant_created", "tenant_id", "admitted_at", "id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    budget_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_budgets.id", ondelete="RESTRICT")
    )
    dispatch_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("dispatch_price_bindings.attempt_id", ondelete="RESTRICT")
    )
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="RESTRICT")
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(28, 12))
    admission_sha256: Mapped[str] = mapped_column(String(71))
    state: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int] = mapped_column(BigInteger)
    claim_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    admitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FinancialBudgetEvent(Base):
    __tablename__ = "financial_budget_events"
    __table_args__ = (
        UniqueConstraint("budget_id", "operation_id"),
        UniqueConstraint("budget_id", "revision"),
        UniqueConstraint("budget_id", "posting_id"),
        UniqueConstraint("reservation_id", "reservation_revision"),
        CheckConstraint("revision>=2 AND held_after>=0", name="projection_valid"),
        CheckConstraint(
            "(kind='EXPENSE' AND posting_id IS NOT NULL AND reservation_id IS NULL "
            "AND reservation_revision IS NULL AND next_state IS NULL AND resolution_id IS NULL) OR "
            "(kind IN ('ADMIT','CLAIM','UNCERTAIN','CANCEL') AND posting_id IS NULL "
            "AND reservation_id IS NOT NULL AND reservation_revision IS NOT NULL "
            "AND next_state IS NOT NULL AND resolution_id IS NULL) OR "
            "(kind='RESOLVE' AND resolution_id IS NOT NULL AND posting_id IS NULL "
            "AND reservation_id IS NOT NULL AND reservation_revision IS NOT NULL "
            "AND next_state='RESOLVED')",
            name="source_kind_valid",
        ),
        Index("ix_financial_budget_events_recorded", "budget_id", "recorded_at", "id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    budget_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_budgets.id", ondelete="RESTRICT")
    )
    operation_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    fingerprint: Mapped[str] = mapped_column(String(71))
    kind: Mapped[str] = mapped_column(String(16))
    revision: Mapped[int] = mapped_column(BigInteger)
    reservation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("financial_reservations.id", ondelete="RESTRICT")
    )
    reservation_revision: Mapped[int | None] = mapped_column(BigInteger)
    resolution_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("financial_terminal_resolutions.id", ondelete="RESTRICT"), unique=True
    )
    posting_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("expense_postings.id", ondelete="RESTRICT")
    )
    next_state: Mapped[str | None] = mapped_column(String(16))
    held_delta: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    expense_delta: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    held_after: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    expense_after: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


# Local0096 model discovery; no runtime role or verifier is installed by importing metadata.
from sbam_api.financial_reservations import terminal_models  # noqa: E402, F401
