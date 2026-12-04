"""Retained financial namespace, price evidence and per-attempt historical selection."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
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


class FinancialAccount(Base):
    """Immutable financial identity, not a credential, wallet or account-enabled flag."""

    __tablename__ = "financial_accounts"
    __table_args__ = (UniqueConstraint("provider", "external_account_ref"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    provider: Mapped[str] = mapped_column(String(96))
    external_account_ref: Mapped[str] = mapped_column(String(160))
    verification_sha256: Mapped[str] = mapped_column(String(71))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class UsagePriceVersion(Base):
    __tablename__ = "usage_price_versions"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "financial_account_id",
            "model",
            "fingerprint",
            name="uq_usage_price_version_binding",
        ),
        CheckConstraint("effective_from < effective_until", name="valid_interval"),
        Index(
            "ix_usage_price_versions_account_model_start",
            "financial_account_id",
            "model",
            "effective_from",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    financial_account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("financial_accounts.id", ondelete="RESTRICT")
    )
    model: Mapped[str] = mapped_column(String(200))
    fingerprint: Mapped[str] = mapped_column(String(71))
    currency: Mapped[str] = mapped_column(String(3))
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    effective_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict[str, Any]] = mapped_column(Json)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class DispatchPriceRecord(Base):
    """Attempt identity is global; changing tenant attribution cannot create a second binding."""

    __tablename__ = "dispatch_price_bindings"
    __table_args__ = (
        ForeignKeyConstraint(
            ["price_version_id", "financial_account_id", "model", "price_fingerprint"],
            [
                "usage_price_versions.id",
                "usage_price_versions.financial_account_id",
                "usage_price_versions.model",
                "usage_price_versions.fingerprint",
            ],
            name="fk_dispatch_price_exact_version",
            ondelete="RESTRICT",
        ),
        Index("ix_dispatch_price_bindings_tenant_created", "tenant_id", "created_at", "attempt_id"),
    )
    attempt_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="RESTRICT")
    )
    price_version_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    financial_account_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    model: Mapped[str] = mapped_column(String(200))
    price_fingerprint: Mapped[str] = mapped_column(String(71))
    pricing_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attribution: Mapped[list[str | None]] = mapped_column(Json)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


# Import additional private finance tables for the existing models-module discovery convention.
from sbam_api.accounting.ledger import models as ledger_models  # noqa: E402, F401
