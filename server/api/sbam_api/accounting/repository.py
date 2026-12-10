"""Owner-controlled finance catalog. Caller commits before provider dispatch; no provider I/O."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sbam_contracts.canonical import sha256_of
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from sbam_api.accounting.models import DispatchPriceRecord, FinancialAccount, UsagePriceVersion
from sbam_api.metering.identity import Attribution, _uuid
from sbam_api.metering.pricing import DispatchPriceBinding, PriceRule, PriceVersion, _decimal


class CatalogError(RuntimeError):
    """Conflicting immutable history, missing authority or corrupt stored evidence."""


@dataclass(frozen=True, slots=True)
class DispatchAuthorization:
    binding: DispatchPriceBinding
    attribution: Attribution

    def __post_init__(self) -> None:
        if not isinstance(self.binding, DispatchPriceBinding) or not isinstance(
            self.attribution, Attribution
        ):
            raise ValueError("validated dispatch binding and attribution required")


def _price(payload: dict[str, Any]) -> PriceVersion:
    try:
        price = PriceVersion(
            uuid.UUID(payload["id"]),
            uuid.UUID(payload["financial_account_id"]),
            payload["model"],
            payload["currency"],
            datetime.fromisoformat(payload["effective_from"]),
            datetime.fromisoformat(payload["effective_until"]),
            payload["source_sha256"],
            tuple(
                PriceRule(meter, unit, _decimal(int(rate), 12), tuple(children), int(denominator))
                for meter, unit, rate, denominator, children in payload["rules"]
            ),
        )
        if price.canonical_payload() != payload:
            raise CatalogError("stored price is not the exact canonical version")
        return price
    except (KeyError, ValueError, TypeError, ArithmeticError) as exc:
        raise CatalogError("stored price document is malformed") from exc


def _scope(attribution: Attribution) -> list[str | None]:
    return [
        str(value) if value is not None else None
        for value in (
            attribution.tenant_id,
            attribution.project_id,
            attribution.user_id,
            attribution.run_id,
            attribution.attempt_id,
        )
    ]


class PriceCatalog:
    """Private authority repository, deliberately not a tenant-facing base repository."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def _clean(self) -> None:
        if self.session.new or self.session.dirty or self.session.deleted:
            raise CatalogError("catalog requires a clean dedicated finance session")

    def _insert(
        self, model: type[UsagePriceVersion] | type[DispatchPriceRecord], values: dict[str, Any]
    ) -> None:
        dialect = self.session.get_bind().dialect.name
        factory = (
            pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
        )
        if factory is None:
            raise CatalogError("unsupported catalog database")
        self.session.execute(factory(model).values(**values).on_conflict_do_nothing())

    def get(self, version_id: uuid.UUID) -> PriceVersion:
        _uuid(version_id)
        row = self.session.scalar(
            select(UsagePriceVersion)
            .where(UsagePriceVersion.id == version_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise CatalogError("historical price does not exist")
        price = _price(row.payload)
        if (
            price.id != row.id
            or price.financial_account_id != row.financial_account_id
            or price.model != row.model
            or price.currency != row.currency
            or price.fingerprint() != row.fingerprint
            or sha256_of(row.payload) != row.fingerprint
        ):
            raise CatalogError("stored price projections or fingerprint are inconsistent")
        # SQLite does not retain timezone information; document instants remain authoritative.
        if self.session.get_bind().dialect.name == "postgresql" and (
            price.effective_from != row.effective_from
            or price.effective_until != row.effective_until
        ):
            raise CatalogError("stored price validity projection is inconsistent")
        return price

    def publish(self, price: PriceVersion) -> PriceVersion:
        self._clean()
        if not isinstance(price, PriceVersion):
            raise CatalogError("validated immutable price required")
        account = self.session.scalar(
            select(FinancialAccount.id)
            .where(FinancialAccount.id == price.financial_account_id)
            .with_for_update(read=True)
        )
        if account is None:
            raise CatalogError("financial account namespace is not registered")
        self._insert(
            UsagePriceVersion,
            {
                "id": price.id,
                "financial_account_id": price.financial_account_id,
                "model": price.model,
                "fingerprint": price.fingerprint(),
                "currency": price.currency,
                "effective_from": price.effective_from,
                "effective_until": price.effective_until,
                "payload": price.canonical_payload(),
            },
        )
        existing = self.get(price.id)
        if existing.fingerprint() != price.fingerprint():
            raise CatalogError("price version identity is already bound to different contents")
        return existing

    def capture_dispatch(
        self,
        attempt_id: uuid.UUID,
        binding: DispatchPriceBinding,
        authority: Callable[[uuid.UUID], DispatchAuthorization | None],
    ) -> DispatchAuthorization:
        """Only immutable dispatch lineage may choose attribution and frozen price selection.

        Authority resolves before any account/price locks. No RPC under those locks. This
        captures a price; it neither authorizes dispatch nor claims an external call occurred.
        """
        self._clean()
        _uuid(attempt_id)
        if not isinstance(binding, DispatchPriceBinding):
            raise CatalogError("validated dispatch binding required")
        if self.session.in_transaction():
            raise CatalogError("dispatch authority requires a fresh transaction without held locks")
        authorized = authority(attempt_id)
        self._clean()
        if self.session.in_transaction():
            raise CatalogError("dispatch authority must not use the finance transaction")
        if not isinstance(authorized, DispatchAuthorization) or authorized.binding != binding:
            raise CatalogError("immutable dispatch price authority is missing or mismatched")
        attribution = authorized.attribution
        if attribution.tenant_id is not None and attribution.attempt_id != attempt_id:
            raise CatalogError("tenant attribution must bind the exact dispatch attempt")
        account = self.session.scalar(
            select(FinancialAccount.id)
            .where(FinancialAccount.id == binding.financial_account_id)
            .with_for_update(read=True)
        )
        if account is None:
            raise CatalogError("financial account namespace is not registered")
        price = self.get(binding.price_version_id)
        if (
            price.fingerprint() != binding.price_fingerprint
            or price.financial_account_id != binding.financial_account_id
            or price.model != binding.model
            or not price.effective_from <= binding.pricing_at < price.effective_until
        ):
            raise CatalogError("dispatch selection does not match historical price validity")
        self._insert(
            DispatchPriceRecord,
            {
                "attempt_id": attempt_id,
                "tenant_id": attribution.tenant_id,
                "price_version_id": binding.price_version_id,
                "financial_account_id": binding.financial_account_id,
                "model": binding.model,
                "price_fingerprint": binding.price_fingerprint,
                "pricing_at": binding.pricing_at,
                "attribution": _scope(attribution),
            },
        )
        row = self.session.scalar(
            select(DispatchPriceRecord)
            .where(DispatchPriceRecord.attempt_id == attempt_id)
            .execution_options(populate_existing=True)
        )
        if (
            row is None
            or row.attribution != _scope(attribution)
            or (row.price_version_id, row.financial_account_id, row.model, row.price_fingerprint)
            != (
                binding.price_version_id,
                binding.financial_account_id,
                binding.model,
                binding.price_fingerprint,
            )
        ):
            raise CatalogError("attempt already has a different immutable price or attribution")
        stored_time = row.pricing_at
        if stored_time.utcoffset() is None:
            stored_time = stored_time.replace(tzinfo=binding.pricing_at.tzinfo)
        if stored_time != binding.pricing_at or row.tenant_id != attribution.tenant_id:
            raise CatalogError("attempt already has a different pricing instant or tenant")
        return authorized
