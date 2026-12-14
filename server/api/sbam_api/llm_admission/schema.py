"""Disabled slice-A model contract, not runtime enrollment or installed grants.

Source cap IDs/versions and authority captures are historical data, not grants or FKs to
mutable current policy/epochs. No worker adapter, budget enrollment or caller privilege.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, ProjectOwned, scope_key, scoped_fk, utcnow

Json = JSON().with_variant(JSONB(), "postgresql")


class AccountAdmissionMode(Base):
    __tablename__ = "account_admission_modes"
    __table_args__ = (
        CheckConstraint("mode IN ('LEGACY','QUIESCED','FINANCIAL')", name="mode_valid"),
        CheckConstraint("generation>=1 AND changed_at>=created_at", name="generation_clock_valid"),
    )
    financial_account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_accounts.id", ondelete="RESTRICT"), primary_key=True
    )
    mode: Mapped[str] = mapped_column(String(16))
    generation: Mapped[int] = mapped_column(BigInteger)
    rollout_sha256: Mapped[str] = mapped_column(String(71))
    audit_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("audit_log.id", ondelete="RESTRICT"), unique=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AdmissionPolicySnapshot(ProjectOwned, Base):
    __tablename__ = "admission_policy_snapshots"
    __table_args__ = (
        scope_key(),
        UniqueConstraint("tenant_id", "project_id", "fingerprint"),
        CheckConstraint(
            "(cap_source_id IS NULL AND cap_source_version=0) OR "
            "(cap_source_id IS NOT NULL AND cap_source_version>=1)",
            name="source_version_valid",
        ),
    )
    # Deliberately no FK to current project_token_caps, including its source UUID.
    cap_source_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    cap_source_version: Mapped[int] = mapped_column(BigInteger)
    fingerprint: Mapped[str] = mapped_column(String(71))
    policy_document: Mapped[dict[str, Any]] = mapped_column(Json)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AdmissionInvocation(ProjectOwned, Base):
    __tablename__ = "admission_invocations"
    __table_args__ = (
        scope_key(),
        UniqueConstraint("tenant_id", "project_id", "logical_command_key", "call_slot"),
        CheckConstraint(
            "backend IN ('LEGACY','FINANCIAL') AND mode_generation>=1", name="backend_valid"
        ),
        scoped_fk("admission_invocations", "execution_id", "temporal_runs", ondelete="RESTRICT"),
        scoped_fk("admission_invocations", "user_id", "users", project=False, ondelete="RESTRICT"),
    )
    logical_command_key: Mapped[str] = mapped_column(String(71))
    call_slot: Mapped[str] = mapped_column(String(128))
    financial_account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_accounts.id", ondelete="RESTRICT")
    )
    backend: Mapped[str] = mapped_column(String(16))
    mode_generation: Mapped[int] = mapped_column(BigInteger)
    execution_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    request_sha256: Mapped[str] = mapped_column(String(71))
    prompt_sha256: Mapped[str] = mapped_column(String(71))
    schema_sha256: Mapped[str] = mapped_column(String(71))
    routing_sha256: Mapped[str] = mapped_column(String(71))
    source_ref_sha256: Mapped[str] = mapped_column(String(71))


class AdmissionAttempt(ProjectOwned, Base):
    __tablename__ = "admission_attempts"
    __table_args__ = (
        scope_key(),
        UniqueConstraint("invocation_id", "ordinal"),
        CheckConstraint("ordinal>=1 AND transition_version>=1", name="ordinal_version_valid"),
        CheckConstraint(
            "state IN ('PREPARED','ADMITTED','CLAIMED','OBSERVED','UNCERTAIN',"
            "'REFUSED','CANCELLED')",
            name="state_valid",
        ),
        CheckConstraint("dispatch_id IS NULL OR dispatch_id=id", name="exact_dispatch_id"),
        CheckConstraint(
            "(state IN ('CLAIMED','OBSERVED','UNCERTAIN') AND claim_id IS NOT NULL) OR "
            "(state IN ('PREPARED','ADMITTED','REFUSED','CANCELLED') AND claim_id IS NULL)",
            name="claim_state_valid",
        ),
        scoped_fk(
            "admission_attempts", "invocation_id", "admission_invocations", ondelete="RESTRICT"
        ),
        scoped_fk(
            "admission_attempts",
            "policy_snapshot_id",
            "admission_policy_snapshots",
            ondelete="RESTRICT",
        ),
        Index("ix_admission_attempts_scope_state", "tenant_id", "project_id", "state", "id"),
    )
    invocation_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    ordinal: Mapped[int] = mapped_column(BigInteger)
    policy_snapshot_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    dispatch_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("dispatch_price_bindings.attempt_id", ondelete="RESTRICT"), unique=True
    )
    financial_reservation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("financial_reservations.id", ondelete="RESTRICT"), unique=True
    )
    request_sha256: Mapped[str] = mapped_column(String(71))
    authority_ref_sha256: Mapped[str] = mapped_column(String(71))
    original_fence_sha256: Mapped[str] = mapped_column(String(71))
    state: Mapped[str] = mapped_column(String(16))
    transition_version: Mapped[int] = mapped_column(BigInteger)
    claim_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    prepared_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    admitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AdmissionAttemptEvent(ProjectOwned, Base):
    __tablename__ = "admission_attempt_events"
    __table_args__ = (
        scope_key(),
        UniqueConstraint("attempt_id", "sequence"),
        UniqueConstraint("attempt_id", "operation_id"),
        CheckConstraint("sequence>=1 AND attempt_version>=1", name="sequence_valid"),
        scoped_fk(
            "admission_attempt_events", "attempt_id", "admission_attempts", ondelete="RESTRICT"
        ),
    )
    attempt_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    sequence: Mapped[int] = mapped_column(BigInteger)
    operation_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    attempt_version: Mapped[int] = mapped_column(BigInteger)
    prior_state: Mapped[str | None] = mapped_column(String(16))
    next_state: Mapped[str] = mapped_column(String(16))
    fingerprint: Mapped[str] = mapped_column(String(71))
    evidence_sha256: Mapped[str] = mapped_column(String(71))
    quality: Mapped[str] = mapped_column(String(16))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


QUOTA_KINDS = (
    "TOKEN_WORKFLOW",
    "TOKEN_SUB_SKILL",
    "TOKEN_KNOWLEDGE",
    "LEGACY_ESTIMATED_USD_TENANT",
    "LEGACY_ESTIMATED_USD_PROJECT",
    "LEGACY_ESTIMATED_USD_BUILD",
)


class ScopedQuotaReservation(ProjectOwned, Base):
    __tablename__ = "scoped_quota_reservations"
    __table_args__ = (
        scope_key(),
        UniqueConstraint("attempt_id", "scope_kind"),
        CheckConstraint(
            "reserved>=0 AND held>=0 AND consumed>=0 AND transition_version>=1",
            name="projection_valid",
        ),
        CheckConstraint("unit IN ('TOKEN','USD')", name="unit_valid"),
        CheckConstraint(
            "state IN ('HELD','CLAIMED','UNCERTAIN','RESOLVED','RELEASED')", name="state_valid"
        ),
        scoped_fk(
            "scoped_quota_reservations", "attempt_id", "admission_attempts", ondelete="RESTRICT"
        ),
        scoped_fk(
            "scoped_quota_reservations",
            "policy_snapshot_id",
            "admission_policy_snapshots",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_scoped_quota_reservations_scope_state",
            "tenant_id",
            "scope_kind",
            "scope_key",
            "state",
        ),
    )
    attempt_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    policy_snapshot_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    scope_kind: Mapped[str] = mapped_column(String(40))
    scope_key: Mapped[str] = mapped_column(String(71))
    unit: Mapped[str] = mapped_column(String(8))
    reserved: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    held: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    consumed: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    state: Mapped[str] = mapped_column(String(16))
    transition_version: Mapped[int] = mapped_column(BigInteger)
    claim_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    resolution_sha256: Mapped[str | None] = mapped_column(String(71))


class ScopedQuotaEvent(ProjectOwned, Base):
    __tablename__ = "scoped_quota_events"
    __table_args__ = (
        scope_key(),
        UniqueConstraint("reservation_id", "sequence"),
        UniqueConstraint("reservation_id", "operation_id"),
        UniqueConstraint("reservation_id", "usage_observation_id"),
        UniqueConstraint("reservation_id", "legacy_call_id"),
        CheckConstraint(
            "sequence>=1 AND reservation_version>=1 AND held_after>=0 AND consumed_after>=0",
            name="projection_valid",
        ),
        scoped_fk(
            "scoped_quota_events",
            "reservation_id",
            "scoped_quota_reservations",
            ondelete="RESTRICT",
        ),
        scoped_fk("scoped_quota_events", "legacy_call_id", "llm_calls", ondelete="RESTRICT"),
        Index(
            "ix_scoped_quota_events_scope_recorded",
            "tenant_id",
            "scope_kind",
            "scope_key",
            "recorded_at",
            "id",
        ),
    )
    reservation_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    sequence: Mapped[int] = mapped_column(BigInteger)
    operation_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    reservation_version: Mapped[int] = mapped_column(BigInteger)
    scope_kind: Mapped[str] = mapped_column(String(40))
    scope_key: Mapped[str] = mapped_column(String(71))
    unit: Mapped[str] = mapped_column(String(8))
    kind: Mapped[str] = mapped_column(String(16))
    prior_state: Mapped[str | None] = mapped_column(String(16))
    next_state: Mapped[str] = mapped_column(String(16))
    held_delta: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    consumed_delta: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    held_after: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    consumed_after: Mapped[Decimal] = mapped_column(Numeric(38, 12))
    usage_observation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("usage_observations.id", ondelete="RESTRICT")
    )
    legacy_call_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    fingerprint: Mapped[str] = mapped_column(String(71))
    quality: Mapped[str] = mapped_column(String(16))
    evidence_sha256: Mapped[str] = mapped_column(String(71))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
