"""Disabled0096 privileged financial evidence. No runtime role, verifier or enrollment.

Global finance ownership is explicit: tenant access derives only through reviewed source
references and private command entries, never a missing tenant context or wildcard RLS row.
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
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


class FinancialVerifierEnrollment(Base):
    __tablename__ = "financial_verifier_enrollments"
    __table_args__ = (
        CheckConstraint(
            "generation>=1 AND valid_from<valid_until", name="generation_interval_valid"
        ),
        CheckConstraint("can_bound OR can_terminal", name="capability_required"),
        CheckConstraint(
            "(retired_at IS NULL)=(retirement_audit_id IS NULL)", name="retirement_audit_pair"
        ),
    )
    authority_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    generation: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    financial_account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_accounts.id", ondelete="RESTRICT")
    )
    verifier_kind: Mapped[str] = mapped_column(String(128))
    key_version: Mapped[str] = mapped_column(String(160))
    can_bound: Mapped[bool] = mapped_column(Boolean)
    can_terminal: Mapped[bool] = mapped_column(Boolean)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    evidence_sha256: Mapped[str] = mapped_column(String(71))
    audit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("audit_log.id", ondelete="RESTRICT"), unique=True
    )
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retirement_audit_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("audit_log.id", ondelete="RESTRICT"), unique=True
    )


Index(
    "uq_financial_verifier_active_authority",
    FinancialVerifierEnrollment.financial_account_id,
    FinancialVerifierEnrollment.authority_id,
    unique=True,
    postgresql_where=FinancialVerifierEnrollment.retired_at.is_(None),
)


class FinancialTerminalResolution(Base):
    __tablename__ = "financial_terminal_resolutions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["authority_id", "enrollment_generation"],
            [
                "financial_verifier_enrollments.authority_id",
                "financial_verifier_enrollments.generation",
            ],
            name="fk_terminal_resolution_enrollment",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("budget_id", "operation_id"),
        CheckConstraint(
            "expected_reservation_revision>=1 AND expected_budget_revision>=1 AND "
            "census_count BETWEEN 1 AND 100 AND "
            "expected_reservation_state IN ('CLAIMED','UNCERTAIN')",
            name="captures_valid",
        ),
        CheckConstraint(
            "(status='FINALIZED' AND actual_total<>0) OR "
            "(status='VERIFIED_ZERO' AND actual_total=0)",
            name="explicit_final_status",
        ),
        CheckConstraint(
            "verified_at<valid_until AND recorded_at>=verified_at AND recorded_at<valid_until",
            name="receipt_clock_valid",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    financial_account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_accounts.id", ondelete="RESTRICT")
    )
    budget_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_budgets.id", ondelete="RESTRICT")
    )
    reservation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_reservations.id", ondelete="RESTRICT"), unique=True
    )
    dispatch_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("dispatch_price_bindings.attempt_id", ondelete="RESTRICT"), unique=True
    )
    invocation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("admission_invocations.id", ondelete="RESTRICT")
    )
    expected_reservation_state: Mapped[str] = mapped_column(String(16))
    dispatch_fingerprint: Mapped[str] = mapped_column(String(71))
    expected_reservation_revision: Mapped[int] = mapped_column(BigInteger)
    expected_budget_revision: Mapped[int] = mapped_column(BigInteger)
    claim_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    operation_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    authority_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    enrollment_generation: Mapped[int] = mapped_column(BigInteger)
    key_version: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(20))
    actual_total: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    request_fingerprint: Mapped[str] = mapped_column(String(71))
    terminal_fingerprint: Mapped[str] = mapped_column(String(71))
    evidence_sha256: Mapped[str] = mapped_column(String(71))
    reconciliation_sha256: Mapped[str] = mapped_column(String(71))
    census_sha256: Mapped[str] = mapped_column(String(71))
    census_count: Mapped[int] = mapped_column(BigInteger)
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    valid_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class FinancialResolutionEffect(Base):
    __tablename__ = "financial_resolution_effects"
    __table_args__ = (
        UniqueConstraint("resolution_id", "posting_id"),
        CheckConstraint("sequence>=1", name="sequence_positive"),
    )
    resolution_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_terminal_resolutions.id", ondelete="RESTRICT"), primary_key=True
    )
    economic_event_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("expense_events.id", ondelete="RESTRICT"), primary_key=True
    )
    posting_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("expense_postings.id", ondelete="RESTRICT")
    )
    sequence: Mapped[int] = mapped_column(BigInteger)
    statement_fingerprint: Mapped[str] = mapped_column(String(71))
    target_amount: Mapped[Decimal] = mapped_column(Numeric(28, 12))


class FinancialResolutionAttempt(Base):
    __tablename__ = "financial_resolution_attempts"
    __table_args__ = (
        UniqueConstraint("resolution_id", "ordinal"),
        CheckConstraint(
            "ordinal BETWEEN 1 AND 100 AND attempt_revision BETWEEN 1 AND 9007199254740991 "
            "AND (reservation_revision IS NULL OR "
            "reservation_revision BETWEEN 1 AND 9007199254740991)",
            name="captures_positive",
        ),
        CheckConstraint(
            "(reservation_id IS NULL)=(reservation_revision IS NULL)", name="reservation_pair"
        ),
        CheckConstraint(
            "(closure IN ('VERIFIED_FINAL','VERIFIED_ZERO') AND claim_id IS NOT NULL "
            "AND reservation_id IS NOT NULL) OR (closure='VERIFIED_UNSENT' AND claim_id IS NULL)",
            name="closure_claim_valid",
        ),
    )
    resolution_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_terminal_resolutions.id", ondelete="RESTRICT"), primary_key=True
    )
    attempt_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("admission_attempts.id", ondelete="RESTRICT"), primary_key=True
    )
    ordinal: Mapped[int] = mapped_column(BigInteger)
    attempt_revision: Mapped[int] = mapped_column(BigInteger)
    request_sha256: Mapped[str] = mapped_column(String(71))
    reservation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("financial_reservations.id", ondelete="RESTRICT")
    )
    reservation_revision: Mapped[int | None] = mapped_column(BigInteger)
    claim_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    closure: Mapped[str] = mapped_column(String(20))
    reconciliation_sha256: Mapped[str] = mapped_column(String(71))


class FinancialResolutionConflict(Base):
    __tablename__ = "financial_resolution_conflicts"
    __table_args__ = (
        UniqueConstraint("reservation_id", "operation_id", "claimed_fingerprint", "reason"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    financial_account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_accounts.id", ondelete="RESTRICT")
    )
    reservation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_reservations.id", ondelete="RESTRICT")
    )
    operation_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    existing_fingerprint: Mapped[str] = mapped_column(String(71))
    claimed_fingerprint: Mapped[str] = mapped_column(String(71))
    reason: Mapped[str] = mapped_column(String(64))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class FinancialResolutionOutbox(Base):
    __tablename__ = "financial_resolution_outbox"
    __table_args__ = (
        UniqueConstraint("resolution_id", "kind"),
        UniqueConstraint("conflict_id", "kind"),
        CheckConstraint(
            "(resolution_id IS NOT NULL AND conflict_id IS NULL AND kind='FINANCIAL_RESOLVED') OR "
            "(resolution_id IS NULL AND conflict_id IS NOT NULL "
            "AND kind='FINANCIAL_RESOLUTION_QUARANTINED')",
            name="source_kind_valid",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    resolution_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("financial_terminal_resolutions.id", ondelete="RESTRICT")
    )
    conflict_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("financial_resolution_conflicts.id", ondelete="RESTRICT")
    )
    kind: Mapped[str] = mapped_column(String(40))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
