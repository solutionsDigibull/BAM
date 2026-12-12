"""Atomic private actual-expense ledger; caller commits before acknowledging a report."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from sbam_contracts.canonical import sha256_of
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from sbam_api.accounting.expenses import (
    ExpenseStatement,
    ExpenseVerification,
    money_decimal,
    money_units,
)
from sbam_api.accounting.ledger.models import (
    ExpenseConflict,
    ExpenseEvent,
    ExpenseOutbox,
    ExpensePosting,
    ExpenseReceipt,
    ProducerFinancialBinding,
)
from sbam_api.accounting.models import FinancialAccount
from sbam_api.core.ids import uuid7
from sbam_api.metering.identity import attribution_scope
from sbam_api.metering.models import UsageObservation


class ExpenseError(RuntimeError):
    """No acknowledgement: authority, source binding or stored evidence is invalid."""


@dataclass(frozen=True, slots=True)
class ExpenseResult:
    outcome: Literal["POSTED", "REPLAY", "QUARANTINED"]
    posting_id: uuid.UUID | None = None
    conflict_id: uuid.UUID | None = None
    sequence: int | None = None


class ExpenseRepository:
    def __init__(
        self, session: Session, authority: Callable[[ExpenseStatement], ExpenseVerification | None]
    ) -> None:
        self.session, self.authority = session, authority

    def _clean(self) -> None:
        if self.session.new or self.session.dirty or self.session.deleted:
            raise ExpenseError("expense ingestion requires a clean dedicated finance session")

    def _insert(self, model: type[Any], values: dict[str, Any]) -> bool:
        dialect = self.session.get_bind().dialect.name
        factory = (
            pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
        )
        if factory is None:
            raise ExpenseError("unsupported expense ledger database")
        # All callers have a primary key, including the composite receipt key.
        first_key = next(iter(model.__table__.primary_key.columns))
        return (
            self.session.scalar(
                factory(model).values(**values).on_conflict_do_nothing().returning(first_key)
            )
            is not None
        )

    def _event(self, command: ExpenseStatement) -> ExpenseEvent | None:
        return self.session.scalar(
            select(ExpenseEvent)
            .where(
                ExpenseEvent.financial_account_id == command.financial_account_id,
                ExpenseEvent.source_generation == command.source_generation,
                ExpenseEvent.economic_key == command.economic_key,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    def _conflict(self, command: ExpenseStatement, reason: str) -> ExpenseResult:
        values = {
            "id": uuid7(),
            "financial_account_id": command.financial_account_id,
            "source_generation": command.source_generation,
            "economic_key": command.economic_key,
            "source_revision": command.source_revision,
            "expected_sequence": command.expected_sequence,
            "observation_id": command.observation_id,
            "claimed_attribution": attribution_scope(command.attribution),
            "payload": command.canonical_payload(),
            "fingerprint": command.fingerprint(),
            "reason": reason,
        }
        created = self._insert(ExpenseConflict, values)
        row = self.session.scalar(
            select(ExpenseConflict).where(
                ExpenseConflict.financial_account_id == command.financial_account_id,
                ExpenseConflict.source_generation == command.source_generation,
                ExpenseConflict.economic_key == command.economic_key,
                ExpenseConflict.source_revision == command.source_revision,
                ExpenseConflict.fingerprint == command.fingerprint(),
                ExpenseConflict.reason == reason,
            )
        )
        if row is None:
            raise ExpenseError("expense conflict registry is not visible; retry transaction")
        if sha256_of(row.payload) != row.fingerprint:
            raise ExpenseError("stored expense quarantine evidence is inconsistent")
        if created:
            self.session.add(ExpenseOutbox(conflict_id=row.id, kind="EXPENSE_QUARANTINED"))
            self.session.flush()
        return ExpenseResult("QUARANTINED", conflict_id=row.id)

    def _receipt(
        self, posting_id: uuid.UUID, command: ExpenseStatement, verification: ExpenseVerification
    ) -> None:
        self._insert(
            ExpenseReceipt,
            {
                "posting_id": posting_id,
                "observation_id": command.observation_id,
                "observation_fingerprint": verification.observation_fingerprint,
                "verifier_version": verification.verifier_version,
            },
        )

    def submit(self, command: ExpenseStatement) -> ExpenseResult:
        self._clean()
        if not isinstance(command, ExpenseStatement) or self.session.in_transaction():
            raise ExpenseError("validated statement and fresh finance transaction are required")
        # Resolve actual economic truth and source linkage BEFORE account/event locks.
        verification = self.authority(command)
        self._clean()
        if self.session.in_transaction():
            raise ExpenseError("verifier must not use the finance transaction")
        if (
            not isinstance(verification, ExpenseVerification)
            or verification.statement_fingerprint != command.fingerprint()
        ):
            raise ExpenseError("verified actual economic statement is missing or mismatched")
        account = self.session.scalar(
            select(FinancialAccount.id)
            .where(FinancialAccount.id == command.financial_account_id)
            .with_for_update(read=True)
        )
        fact = self.session.get(UsageObservation, command.observation_id, populate_existing=True)
        if account is None or fact is None:
            raise ExpenseError("financial account or accepted raw observation is missing")
        producer = self.session.get(
            ProducerFinancialBinding, fact.producer_id, populate_existing=True
        )
        if producer is None or producer.financial_account_id != command.financial_account_id:
            raise ExpenseError("verified producer/financial account mapping is required")
        if (
            sha256_of(fact.payload) != fact.fingerprint
            or fact.fingerprint != verification.observation_fingerprint
            or fact.payload.get("attribution") != attribution_scope(command.attribution)
            or fact.payload.get("evidence_sha256") is None
        ):
            raise ExpenseError("verified raw evidence or immutable attribution does not match")
        current = self._event(command)
        if current is None:
            if command.expected_sequence != 0:
                return self._conflict(command, "STALE_SEQUENCE")
            self._insert(
                ExpenseEvent,
                {
                    "id": uuid7(),
                    "financial_account_id": command.financial_account_id,
                    "source_generation": command.source_generation,
                    "economic_key": command.economic_key,
                    "tenant_id": command.attribution.tenant_id,
                    "attribution": attribution_scope(command.attribution),
                    "currency": command.currency,
                    "latest_sequence": 1,
                    "latest_revision": command.source_revision,
                    "net_amount": command.target_amount,
                },
            )
            current = self._event(command)
        if current is None:
            raise ExpenseError("economic event identity is not visible; retry transaction")
        if current.attribution != attribution_scope(command.attribution):
            return self._conflict(command, "ATTRIBUTION_MISMATCH")
        if current.currency != command.currency:
            return self._conflict(command, "CURRENCY_MISMATCH")
        prior = self.session.scalar(
            select(ExpensePosting).where(
                ExpensePosting.event_id == current.id,
                ExpensePosting.source_revision == command.source_revision,
            )
        )
        if prior is not None:
            if prior.fingerprint != command.fingerprint():
                return self._conflict(command, "STATEMENT_CONFLICT")
            self._receipt(prior.id, command, verification)
            return ExpenseResult("REPLAY", prior.id, sequence=prior.sequence)
        # A just-created event has no posting yet; all other revisions must move forward.
        has_posting = (
            self.session.scalar(
                select(ExpensePosting.id).where(ExpensePosting.event_id == current.id).limit(1)
            )
            is not None
        )
        if has_posting:
            if command.source_revision <= current.latest_revision:
                return self._conflict(command, "STALE_REVISION")
            if command.expected_sequence != current.latest_sequence:
                return self._conflict(command, "STALE_SEQUENCE")
            if current.latest_sequence == 2**31 - 1:
                raise ExpenseError("expense sequence exhausted; reconciliation required")
            before = money_units(current.net_amount)
            sequence = current.latest_sequence + 1
            current.latest_sequence, current.latest_revision = sequence, command.source_revision
            current.net_amount = command.target_amount
            self.session.flush()
        else:
            before, sequence = 0, 1
        id = uuid7()
        self.session.add(
            ExpensePosting(
                id=id,
                event_id=current.id,
                sequence=sequence,
                source_revision=command.source_revision,
                observation_id=command.observation_id,
                fingerprint=command.fingerprint(),
                economic_evidence_sha256=command.economic_evidence_sha256,
                verifier_version=verification.verifier_version,
                kind=command.kind,
                before_amount=money_decimal(before),
                target_amount=command.target_amount,
                delta=money_decimal(money_units(command.target_amount) - before),
            )
        )
        self.session.flush()
        self.session.add(ExpenseOutbox(posting_id=id, kind="EXPENSE_POSTED"))
        self.session.flush()
        self._receipt(id, command, verification)
        return ExpenseResult("POSTED", id, sequence=sequence)
