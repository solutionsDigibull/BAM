"""Immutable cap-policy evidence using the existing BudgetCaps wire model.

These internal values cannot attest live cap reads, actor grants, guarded SQL or price bounds.
They perform no I/O, fallback enrollment, policy mutation, reservation or provider dispatch.
"""

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sbam_contracts.budget import BudgetCaps
from sbam_contracts.canonical import sha256_of

from sbam_api.accounting.expenses import money_decimal, money_units
from sbam_api.metering.identity import _identifier, _uuid

FORMAT = "bam.admission-policy-snapshot/v1"
TOKEN_DEFINITION = sha256_of(
    {
        "schema": BudgetCaps.model_json_schema(),
        "defaults": BudgetCaps().model_dump(mode="json"),
    }
)


class PolicySnapshotError(ValueError):
    """Missing/malformed or changed policy evidence; no implicit live-default fallback."""


@dataclass(frozen=True, slots=True)
class MonetaryProfile:
    """Versioned legacy workload-spend limits, never actual expense/customer billing."""

    version: str
    tenant_usd: Decimal | None
    project_usd: Decimal | None
    build_usd: Decimal | None

    def __post_init__(self) -> None:
        _identifier(self.version, 128)
        for value in (self.tenant_usd, self.project_usd, self.build_usd):
            if value is not None and money_units(value) < 0:
                raise PolicySnapshotError("nonnegative exact legacy USD limit required")

    def document(self) -> dict[str, Any]:
        def amount(value: Decimal | None) -> str | None:
            return None if value is None else format(money_decimal(money_units(value)), "f")

        return {
            "version": self.version,
            "basis": "LEGACY_ESTIMATED_USD",
            "unit": "USD",
            "reservation_boundary": "AT_OR_ABOVE_DENIES",
            "tenant": amount(self.tenant_usd),
            "project": amount(self.project_usd),
            "build": amount(self.build_usd),
        }

    def fingerprint(self) -> str:
        return sha256_of(["bam.legacy-monetary-profile/v1", self.document()])


@dataclass(frozen=True, slots=True)
class CapPolicySnapshot:
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    cap_source_id: uuid.UUID | None
    cap_source_version: int
    caps: BudgetCaps
    monetary: MonetaryProfile

    def __post_init__(self) -> None:
        _uuid(self.tenant_id)
        _uuid(self.project_id)
        if type(self.cap_source_version) is not int:
            raise PolicySnapshotError("exact cap source version required")
        if self.cap_source_id is None:
            if self.cap_source_version != 0:
                raise PolicySnapshotError(
                    "explicit absent-row default identity requires version zero"
                )
        else:
            _uuid(self.cap_source_id)
            if not 1 <= self.cap_source_version <= 2**63 - 1:
                raise PolicySnapshotError("stored cap source requires positive bounded version")
        if type(self.caps) is not BudgetCaps or not isinstance(self.monetary, MonetaryProfile):
            raise PolicySnapshotError("existing BudgetCaps and explicit monetary profile required")
        # Revalidate fields, including model_construct-created instances, without
        # introducing a second cap contract or silently coercing booleans/floats.
        validated = BudgetCaps.model_validate(self.caps.model_dump(), strict=True)
        object.__setattr__(self, "caps", validated)
        if self.cap_source_id is None and validated != BudgetCaps():
            raise PolicySnapshotError("absent-row snapshot cannot invent different default limits")

    def document(self) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "tenant_id": str(self.tenant_id),
            "project_id": str(self.project_id),
            "cap_source": {
                "kind": "DEFAULT" if self.cap_source_id is None else "ROW",
                "id": str(self.cap_source_id) if self.cap_source_id else None,
                "version": str(self.cap_source_version),
                "token_definition": TOKEN_DEFINITION,
            },
            "caps": self.caps.model_dump(mode="json"),
            "monetary": self.monetary.document(),
            "monetary_fingerprint": self.monetary.fingerprint(),
        }

    def fingerprint(self) -> str:
        # Capture time is stored separately by the future SQL receipt. It cannot
        # mint a new policy identity for an otherwise identical retry/observation.
        return sha256_of(self.document())


def decode_policy(document: Mapping[str, object]) -> CapPolicySnapshot:
    """Strict retained-document decoding, never an authenticated current-policy lookup."""
    try:
        if (
            set(document)
            != {
                "format",
                "tenant_id",
                "project_id",
                "cap_source",
                "caps",
                "monetary",
                "monetary_fingerprint",
            }
            or document["format"] != FORMAT
        ):
            raise ValueError("unsupported policy document")

        def identity(value: object) -> uuid.UUID:
            if not isinstance(value, str):
                raise ValueError("exact UUID text required")
            parsed = uuid.UUID(value)
            if str(parsed) != value:
                raise ValueError("noncanonical UUID text")
            return parsed

        source = document["cap_source"]
        monetary = document["monetary"]
        if not isinstance(source, dict) or set(source) != {
            "kind",
            "id",
            "version",
            "token_definition",
        }:
            raise ValueError("cap source shape")
        if source["token_definition"] != TOKEN_DEFINITION:
            raise ValueError("different cap definition requires explicit migration")
        version = source["version"]
        if not isinstance(version, str) or re.fullmatch(r"0|[1-9][0-9]{0,18}", version) is None:
            raise ValueError("canonical version required")
        if not isinstance(monetary, dict) or set(monetary) != {
            "version",
            "basis",
            "unit",
            "reservation_boundary",
            "tenant",
            "project",
            "build",
        }:
            raise ValueError("monetary shape")
        if (
            monetary["basis"] != "LEGACY_ESTIMATED_USD"
            or monetary["unit"] != "USD"
            or monetary["reservation_boundary"] != "AT_OR_ABOVE_DENIES"
        ):
            raise ValueError("incompatible economic basis")

        def amount(value: object) -> Decimal | None:
            if value is None:
                return None
            if not isinstance(value, str) or re.fullmatch(r"[0-9]{1,16}\.[0-9]{12}", value) is None:
                raise ValueError("canonical fixed point USD text required")
            return Decimal(value)

        if not isinstance(monetary["version"], str):
            raise ValueError("monetary version missing")
        snapshot = CapPolicySnapshot(
            identity(document["tenant_id"]),
            identity(document["project_id"]),
            None if source["id"] is None else identity(source["id"]),
            int(version),
            BudgetCaps.model_validate(document["caps"], strict=True),
            MonetaryProfile(
                monetary["version"],
                amount(monetary["tenant"]),
                amount(monetary["project"]),
                amount(monetary["build"]),
            ),
        )
        if source["kind"] != ("DEFAULT" if snapshot.cap_source_id is None else "ROW"):
            raise ValueError("cap source identity mismatch")
        if snapshot.document() != dict(document):
            raise ValueError("noncanonical or changed policy document")
        return snapshot
    except (ValueError, TypeError, KeyError, AttributeError):
        raise PolicySnapshotError("retained admission policy evidence invalid") from None
