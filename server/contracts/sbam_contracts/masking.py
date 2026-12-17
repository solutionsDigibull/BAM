"""Reversible masking Vault contract (ADR 0030 companion; ported from the input-eval reference's
`knowledge/masking.py`): the shape of one token <-> value mapping in a project's Vault.

A sensitive value found before anything reaches Cognee or an LLM becomes a stable placeholder
token (`<EMAIL_1>`, `<ENDPOINT_2>`); the token -> value map is the project's Vault
(`server/workers/sbam_workers/knowledge/masking.py`, `server/api/sbam_api/knowledge/vault_*`).
`VaultEntry` is what a repository row looks like to another module: it never carries the value
itself (only `unmask`, reading the encrypted column through `connections.crypto`, does that, for an
authorized view or codegen path).

Not registered in `registry.ROOTS`/`gen.py`: the Vault has no client-facing API in this change (no
new endpoint reads or writes it), so there is nothing for the TypeScript generator to emit yet. Add
it there the day a route exposes a Vault entry.
"""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

TOKEN_PATTERN: Final = r"^<[A-Z]+_[0-9]+>$"  # noqa: S105 - a regex pattern, not a credential
MAX_MASK_TEXT: Final = 2_000_000  # generous: a masters.jsonl export or one document's doc.md


class _Dto(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class MaskKind(StrEnum):
    """A token's prefix. The six detectors, plus one kind per admin-flagged Organization field
    (`ORG_SENSITIVE_FIELDS`, upper-cased and without `_`) and `CONFIDENTIAL` for any other
    non-public master's free-text fields (`NOT_PUBLIC`)."""

    CONN = "CONN"
    ENDPOINT = "ENDPOINT"
    EMAIL = "EMAIL"
    IP = "IP"
    PHONE = "PHONE"
    KEY = "KEY"
    LOCATION = "LOCATION"
    EMPLOYEESROLES = "EMPLOYEESROLES"
    DATASOURCES = "DATASOURCES"
    ASSETS = "ASSETS"
    FDENOTES = "FDENOTES"
    CONFIDENTIAL = "CONFIDENTIAL"


class VaultEntry(_Dto):
    """One row of `vault_entries`, without its value. `token` is unique within the project; the
    same plaintext value always maps to the same `token` (checked by a blind lookup tag, never the
    plaintext itself, see `connections.crypto.KeyRing.blind`)."""

    id: UUID
    project_id: UUID
    kind: MaskKind
    token: Annotated[str, Field(pattern=TOKEN_PATTERN, max_length=48)]
    created_at: datetime
