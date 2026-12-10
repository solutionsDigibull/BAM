"""Verified economic statements: no estimated settlement, customer charge or I/O."""

import re
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from sbam_contracts.canonical import HASH_PATTERN, sha256_of

from sbam_api.metering.identity import Attribution, _identifier, _uuid
from sbam_api.metering.pricing import _scaled

ExpenseKind = Literal["REPORT", "CORRECTION", "CREDIT"]


def money_units(value: Decimal) -> int:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError("money must be an exact finite Decimal")
    units = _scaled(value.copy_abs(), 28, 12)
    return -units if value.is_signed() and units else units


def money_decimal(units: int) -> Decimal:
    return Decimal((int(units < 0), tuple(int(d) for d in str(abs(units))), -12))


@dataclass(frozen=True, slots=True)
class ExpenseStatement:
    financial_account_id: uuid.UUID
    source_generation: str
    economic_key: str
    source_revision: int
    observation_id: uuid.UUID
    attribution: Attribution
    currency: str
    target_amount: Decimal
    kind: ExpenseKind
    economic_evidence_sha256: str
    expected_sequence: int

    def __post_init__(self) -> None:
        _uuid(self.financial_account_id)
        _uuid(self.observation_id)
        _identifier(self.source_generation, 128)
        _identifier(self.economic_key, 512)
        if not isinstance(self.attribution, Attribution):
            raise ValueError("immutable attribution is required")
        if not isinstance(self.currency, str) or re.fullmatch(r"[A-Z]{3}", self.currency) is None:
            raise ValueError("explicit currency required")
        for value in (self.source_revision, self.expected_sequence):
            if type(value) is not int or not 0 <= value <= 2**31 - 1:
                raise ValueError("revision and sequence must be bounded nonnegative integers")
        amount = money_units(self.target_amount)
        if self.kind not in ("REPORT", "CORRECTION", "CREDIT"):
            raise ValueError("only verified actual expense statements are eligible")
        if (self.kind == "CREDIT" and amount > 0) or (self.kind != "CREDIT" and amount < 0):
            raise ValueError("negative actual expense requires explicit CREDIT evidence")
        if not isinstance(self.economic_evidence_sha256, str) or not HASH_PATTERN.fullmatch(
            self.economic_evidence_sha256
        ):
            raise ValueError("canonical economic evidence reference required")

    def canonical_payload(self) -> list[Any]:
        # Receipt/raw-observation IDs and retry sequence are not economic content identity.
        return [
            "bam.actual-expense/v1",
            str(self.financial_account_id),
            self.source_generation,
            self.economic_key,
            self.source_revision,
            [
                str(v) if v is not None else None
                for v in (
                    self.attribution.tenant_id,
                    self.attribution.project_id,
                    self.attribution.user_id,
                    self.attribution.run_id,
                    self.attribution.attempt_id,
                )
            ],
            self.currency,
            str(money_units(self.target_amount)),
            self.kind,
            self.economic_evidence_sha256,
        ]

    def fingerprint(self) -> str:
        return sha256_of(self.canonical_payload())


@dataclass(frozen=True, slots=True)
class ExpenseVerification:
    """Authenticated adapter result; hashes alone are not a verification implementation."""

    statement_fingerprint: str
    observation_fingerprint: str
    verifier_version: str

    def __post_init__(self) -> None:
        for value in (self.statement_fingerprint, self.observation_fingerprint):
            if not isinstance(value, str) or not HASH_PATTERN.fullmatch(value):
                raise ValueError("verification must bind exact economic and raw-source contents")
        _identifier(self.verifier_version, 160)
