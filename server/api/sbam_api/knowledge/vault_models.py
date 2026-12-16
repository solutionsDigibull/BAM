"""`vault_entries`: the masking Vault's token <-> value map (ADR 0030 companion; ported from the
input-eval reference's `knowledge/masking.py`). One row per masked value found before anything
reached Cognee or an LLM.

A value is always stored encrypted (`connections.crypto`, the same mechanism as
`project_connections`): `ciphertext` and `key_id` are never null here, because a row only exists
once a value was found and sealed (unlike a connection, which may have metadata and no value yet).
`value_hash` is a blind HMAC-SHA256 lookup tag (`KeyRing.blind`), never the plaintext and never
reversible on its own, so "the same value always gets the same token" never needs a plaintext
index. Nothing here logs, formats or repr's the value.
"""

from sbam_contracts.masking import MaskKind
from sqlalchemy import LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.connections.crypto import Sealed
from sbam_api.db.base import Base, ProjectOwned, status_check


class VaultEntryRow(ProjectOwned, Base):
    __tablename__ = "vault_entries"
    __table_args__ = (
        status_check(MaskKind, "kind"),
        UniqueConstraint("tenant_id", "project_id", "token"),
        UniqueConstraint("tenant_id", "project_id", "value_hash"),
    )

    kind: Mapped[str] = mapped_column(String(32))
    token: Mapped[str] = mapped_column(String(48))  # e.g. "<EMAIL_3>"
    value_hash: Mapped[str] = mapped_column(String(64))  # HMAC-SHA256 hex, blind lookup tag
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)  # nonce || ciphertext || tag
    key_id: Mapped[str] = mapped_column(String(32))

    def sealed(self) -> Sealed:
        return Sealed(self.ciphertext, self.key_id)

    def __repr__(self) -> str:  # never the value
        return f"VaultEntryRow(token={self.token!r})"
