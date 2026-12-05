"""Disabled owner-only adapter from retained actual expense postings to consumer inbox.

No external verifier, provider access, customer usage/billing or actor authorization is
implemented here. Trusted component configuration must precede this SQL-only adapter.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import cast

from sbam_contracts.canonical import sha256_of
from sqlalchemy import select
from sqlalchemy.orm import Session

from sbam_api.accounting.expenses import ExpenseKind, ExpenseStatement, money_decimal, money_units
from sbam_api.accounting.ledger.models import (
    ExpenseEvent,
    ExpenseOutbox,
    ExpensePosting,
    ExpenseReceipt,
    ProducerFinancialBinding,
)
from sbam_api.consumer_inbox.repository import ConsumerInbox, Delivery, InboxError, InboxResult
from sbam_api.metering.identity import Attribution, PhysicalEventKey, _identifier, _uuid
from sbam_api.metering.models import UsageObservation


class ExpenseSourceError(InboxError):
    """Unavailable/out-of-scope/inconsistent accepted source; no effect or ACK."""


@dataclass(frozen=True, slots=True)
class ExpenseConsumerConfig:
    """Trusted deployment enrollment input, NOT a credential or caller-supplied grant."""

    consumer_id: uuid.UUID
    tenant_id: uuid.UUID
    financial_account_id: uuid.UUID

    def __post_init__(self) -> None:
        for value in (self.consumer_id, self.tenant_id, self.financial_account_id):
            _uuid(value)


@dataclass(frozen=True, slots=True)
class RetainedExpense:
    posting_id: uuid.UUID
    event_id: uuid.UUID
    statement: ExpenseStatement
    before_amount: Decimal
    delta: Decimal
    verifier_version: str
    original_observation_fingerprint: str

    def fingerprint(self) -> str:
        return sha256_of(
            [
                "bam.retained-expense-projection/v1",
                str(self.posting_id),
                str(self.event_id),
                self.statement.fingerprint(),
                str(money_units(self.before_amount)),
                # A signed delta may need NUMERIC(29,12), larger than one NUMERIC(28,12)
                # amount. Derive its exact integer rather than narrowing the retained delta.
                str(money_units(self.statement.target_amount) - money_units(self.before_amount)),
                self.verifier_version,
                self.original_observation_fingerprint,
            ]
        )


def _attribution(value: object) -> Attribution:
    if not isinstance(value, list) or len(value) != 5:
        raise ExpenseSourceError("retained source attribution unavailable")
    identities: list[uuid.UUID | None] = []
    try:
        for item in value:
            if item is None:
                identities.append(None)
            elif isinstance(item, str):
                parsed = uuid.UUID(item)
                if str(parsed) != item:
                    raise ValueError("noncanonical identity")
                identities.append(parsed)
            else:
                raise ValueError("invalid identity")
        return Attribution(*identities)
    except (ValueError, TypeError):
        raise ExpenseSourceError("retained source attribution unavailable") from None


class ExpenseInboxAdapter:
    def __init__(self, session: Session, config: ExpenseConsumerConfig) -> None:
        if not isinstance(config, ExpenseConsumerConfig):
            raise ExpenseSourceError("trusted consumer configuration required")
        self.session, self.config = session, config

    def _load(self, outbox_id: uuid.UUID) -> tuple[RetainedExpense, Delivery]:
        _uuid(outbox_id)
        session, config = self.session, self.config
        root = session.get_transaction()
        if root is None or not root.is_active or session.new or session.dirty or session.deleted:
            raise ExpenseSourceError("clean active caller-owned transaction required")
        # All source meaning below is retained/immutable. No latest event amount or
        # mutable transport fields are used as consumer identity or settlement quantity.
        row = session.execute(
            select(ExpensePosting, ExpenseEvent, UsageObservation, ExpenseReceipt)
            .select_from(ExpensePosting)
            .join(ExpenseOutbox, ExpenseOutbox.posting_id == ExpensePosting.id)
            .join(ExpenseEvent, ExpenseEvent.id == ExpensePosting.event_id)
            .join(UsageObservation, UsageObservation.id == ExpensePosting.observation_id)
            .join(
                ExpenseReceipt,
                (ExpenseReceipt.posting_id == ExpensePosting.id)
                & (ExpenseReceipt.observation_id == UsageObservation.id),
            )
            .join(
                ProducerFinancialBinding,
                ProducerFinancialBinding.producer_id == UsageObservation.producer_id,
            )
            .where(
                ExpenseOutbox.id == outbox_id,
                ExpenseOutbox.kind == "EXPENSE_POSTED",
                ExpenseOutbox.conflict_id.is_(None),
                ExpenseEvent.tenant_id == config.tenant_id,
                ExpenseEvent.financial_account_id == config.financial_account_id,
                ProducerFinancialBinding.financial_account_id == config.financial_account_id,
            )
            .execution_options(populate_existing=True, autoflush=False)
        ).one_or_none()
        if row is None:
            raise ExpenseSourceError("retained expense source unavailable")
        posting, economic, raw, receipt = row
        try:
            attribution = _attribution(economic.attribution)
            raw_key = PhysicalEventKey(
                raw.producer_id, raw.source_generation, raw.external_event_key, raw.revision
            )
            if not isinstance(raw.payload, dict) or (
                raw.tenant_id != config.tenant_id
                or attribution.tenant_id != config.tenant_id
                or raw.attempt_id != attribution.attempt_id
                or raw.identity_digest != raw_key.digest()
                or raw.payload.get("key") != raw_key.digest()
                or raw.payload.get("attribution") != economic.attribution
                or raw.payload.get("evidence_sha256") is None
                or sha256_of(raw.payload) != raw.fingerprint
                or receipt.observation_fingerprint != raw.fingerprint
                or receipt.verifier_version != posting.verifier_version
                or economic.latest_sequence < posting.sequence
                or economic.latest_revision < posting.source_revision
            ):
                raise ValueError("retained lineage mismatch")
            _identifier(posting.verifier_version, 160)
            if posting.kind not in ("REPORT", "CORRECTION", "CREDIT"):
                raise ValueError("invalid economic kind")
            statement = ExpenseStatement(
                economic.financial_account_id,
                economic.source_generation,
                economic.economic_key,
                posting.source_revision,
                posting.observation_id,
                attribution,
                economic.currency,
                posting.target_amount,
                cast(ExpenseKind, posting.kind),
                posting.economic_evidence_sha256,
                posting.sequence - 1,
            )
            if statement.fingerprint() != posting.fingerprint or posting.delta != money_decimal(
                money_units(posting.target_amount) - money_units(posting.before_amount)
            ):
                raise ValueError("retained posting mismatch")
            if posting.sequence == 1:
                if money_units(posting.before_amount) != 0:
                    raise ValueError("initial posting baseline mismatch")
            else:
                previous = session.scalar(
                    select(ExpensePosting)
                    .where(
                        ExpensePosting.event_id == economic.id,
                        ExpensePosting.sequence == posting.sequence - 1,
                    )
                    .execution_options(populate_existing=True, autoflush=False)
                )
                if (
                    previous is None
                    or previous.source_revision >= posting.source_revision
                    or money_units(previous.target_amount) != money_units(posting.before_amount)
                ):
                    raise ValueError("retained posting predecessor mismatch")
            source = RetainedExpense(
                posting.id,
                economic.id,
                statement,
                posting.before_amount,
                posting.delta,
                posting.verifier_version,
                raw.fingerprint,
            )
            # Corroborating reports/transport retries still refer to this one posting.
            # Original producer comes from the immutable original observation, not delivery input.
            delivery = Delivery(
                config.consumer_id,
                PhysicalEventKey(raw.producer_id, "bam.expense-posting/v1", str(posting.id)),
                source.fingerprint(),
                config.tenant_id,
            )
        except (ValueError, TypeError, KeyError):
            raise ExpenseSourceError("retained expense evidence is inconsistent") from None
        return source, delivery

    def consume(
        self,
        outbox_id: uuid.UUID,
        effect: Callable[[Session, RetainedExpense], str],
    ) -> InboxResult:
        source, delivery = self._load(outbox_id)
        return ConsumerInbox(self.session).consume(
            delivery, lambda session: effect(session, source)
        )
