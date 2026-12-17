"""Reversible masking + the Vault (ADR 0030 companion; ported from the input-eval reference's
`knowledge/masking.py`): detectors, the admin's flag, masked round-trip, token stability,
encryption at rest and tenant isolation.

SQLite with the real `vault_entries` table (the CHECK on `kind` is enforced there too), the same
pattern as `test_wg16_store.py`: `schema_translate_map` drops the `sbam` schema prefix SQLite
cannot use, and FKs to `tenants`/`projects` are never checked (SQLite does not enforce them unless
asked to, and nothing here asks). Nothing makes a network call.
"""

import hashlib
import os
import re
import tempfile
import uuid
from typing import Any

import pytest
from sbam_api.connections.crypto import DecryptionError, KeyRing
from sbam_api.db.repository import TenantContext
from sbam_api.knowledge.repository import VaultRepository
from sbam_api.knowledge.vault_models import VaultEntryRow
from sbam_workers.knowledge.masking import (
    DETECTORS,
    NOT_PUBLIC,
    ORG_SENSITIVE_FIELDS,
    Masker,
    Vault,
    flagged_from_masters,
    unmask,
)
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

TENANT, OTHER_TENANT = uuid.uuid4(), uuid.uuid4()
PROJECT, OTHER_PROJECT = uuid.uuid4(), uuid.uuid4()
CTX = TenantContext(TENANT, PROJECT)
OTHER_TENANT_CTX = TenantContext(OTHER_TENANT, OTHER_PROJECT)
SAME_TENANT_OTHER_PROJECT_CTX = TenantContext(TENANT, OTHER_PROJECT)


def key() -> bytes:
    return os.urandom(32)


def ring(active: bytes | None = None) -> KeyRing:
    return KeyRing({"k1": active or key()}, "k1")


class World:
    """One SQLite database with only `vault_entries`, for one test."""

    def __init__(self) -> None:
        fd, path = tempfile.mkstemp(prefix="sbam-masking-", suffix=".db")
        os.close(fd)
        engine = create_engine(
            f"sqlite:///{path}",
            connect_args={"check_same_thread": False},
            execution_options={"schema_translate_map": {"sbam": None}},
        )
        VaultEntryRow.metadata.create_all(engine, tables=[VaultEntryRow.__table__])  # type: ignore[list-item]
        self.sessions: sessionmaker[Session] = sessionmaker(engine, expire_on_commit=False)
        self.engine = engine

    def vault(self, ctx: TenantContext, keyring: KeyRing) -> Vault:
        return Vault(self.sessions, ctx, keyring)

    def raw_rows(self) -> list[tuple[Any, ...]]:
        """Every stored column, as the database actually holds it (encryption-at-rest check)."""
        with self.engine.connect() as conn:
            return [tuple(row) for row in conn.execute(text("SELECT * FROM vault_entries"))]


# --- detectors (ported from the reference) --------------------------------------------------------


def test_detector_connection_string() -> None:
    masker = Masker(World().vault(CTX, ring()))
    out = masker.mask("DB: postgresql://u:p@db.internal:5432/app end")
    assert "postgresql://" not in out
    assert "<CONN_1>" in out


def test_detector_internal_endpoint_masked_public_left_alone() -> None:
    masker = Masker(World().vault(CTX, ring()))
    out = masker.mask("internal: https://svc.internal.corp/api/v1 public: https://example.com/docs")
    assert "svc.internal.corp" not in out
    assert "<ENDPOINT_1>" in out
    assert "https://example.com/docs" in out  # a public website is left as it is


def test_detector_ip_addresses_masked() -> None:
    """The `IP` detector matches any IPv4 literal (reference parity): only the `ENDPOINT`
    detector's URL form distinguishes internal from public hosts."""
    masker = Masker(World().vault(CTX, ring()))
    out = masker.mask("internal host 10.2.3.4 and 192.168.1.1, public dns 8.8.8.8")
    assert "10.2.3.4" not in out
    assert "192.168.1.1" not in out
    assert "8.8.8.8" not in out
    assert out.count("<IP_") == 3


def test_detector_email() -> None:
    masker = Masker(World().vault(CTX, ring()))
    out = masker.mask("contact admin@client.example for access")
    assert "admin@client.example" not in out
    assert "<EMAIL_1>" in out


def test_detector_phone() -> None:
    masker = Masker(World().vault(CTX, ring()))
    out = masker.mask("call +1 555 0100 now")
    assert "+1 555 0100" not in out
    assert "<PHONE_1>" in out


def test_detector_key_shapes() -> None:
    masker = Masker(World().vault(CTX, ring()))
    pem_header = "-----" + "BEGIN" + " " + "PRIVATE" + " KEY" + "-----"
    out = masker.mask(
        "sk-"
        + "a" * 20
        + " AKIA"
        + "B" * 16
        + " Bearer "
        + "c" * 24
        + " "
        + pem_header
    )
    assert "sk-" + "a" * 20 not in out
    assert "AKIA" + "B" * 16 not in out
    assert "Bearer " not in out
    assert pem_header not in out
    assert out.count("<KEY_") == 4


def test_detectors_cover_every_kind() -> None:
    assert {kind for kind, _ in DETECTORS} == {"CONN", "ENDPOINT", "EMAIL", "IP", "PHONE", "KEY"}


# --- masked round trip + token stability ----------------------------------------------------------


def test_mask_then_unmask_recovers_exact_original() -> None:
    world = World()
    vault = world.vault(CTX, ring())
    original = (
        "Reach admin@client.example or call +1 555 0100 about postgresql://u:p@db.internal/app"
    )
    masked = Masker(vault).mask(original)
    assert masked != original
    assert unmask(masked, vault) == original


def test_token_stability_same_value_same_token_within_project() -> None:
    world = World()
    vault = world.vault(CTX, ring())
    masker = Masker(vault)
    first = masker.mask("ping admin@client.example")
    second = masker.mask("re: admin@client.example again")
    token = _token_of(first)
    assert token in second
    assert "<EMAIL_1>" in first
    assert "admin@client.example" not in second


def _token_of(text: str) -> str:
    m = re.search(r"<[A-Z]+_\d+>", text)
    assert m is not None
    return m.group(0)


def test_token_stability_across_separate_masker_instances() -> None:
    """Cognee's `add` and the SOW/ISATVON bundle-load path build their own `Masker` for the same
    project; both must land on the same token for the same value (so entities still anchor)."""
    world = World()
    k = ring()
    build_pass = Masker(world.vault(CTX, k)).mask("owner: admin@client.example")
    sow_pass = Masker(world.vault(CTX, k)).mask("cited: admin@client.example")
    assert _token_of(build_pass) == _token_of(sow_pass)


def test_different_values_get_different_numbered_tokens() -> None:
    world = World()
    masker = Masker(world.vault(CTX, ring()))
    out = masker.mask("a@example.com and b@example.com")
    assert "<EMAIL_1>" in out and "<EMAIL_2>" in out


def test_mask_jsonl_masks_every_string_value() -> None:
    world = World()
    masker = Masker(world.vault(CTX, ring()))
    line = '{"master_type":"ORGANIZATION","payload":{"location":"admin@client.example"}}\n'
    out = masker.mask_jsonl(line)
    assert "admin@client.example" not in out
    assert "<EMAIL_1>" in out


# --- the admin's flag (flagged_from_masters) ------------------------------------------------------


def test_flagged_from_masters_organization_fields() -> None:
    masters = (
        '{"master_type":"ORGANIZATION","payload":{"location":"42 Internal Way, Springfield",'
        '"employees_roles":"Jane Doe, CFO"}}\n'
    )
    flagged = flagged_from_masters(masters)
    kinds = {k for k, _ in flagged}
    assert "LOCATION" in kinds
    assert "EMPLOYEESROLES" in kinds
    assert set(ORG_SENSITIVE_FIELDS) == {
        "location",
        "employees_roles",
        "data_sources",
        "assets",
        "fde_notes",
    }


def test_flagged_from_masters_tooling_confidential_endpoint() -> None:
    masters = (
        '{"master_type":"TOOLING","payload":{"owner_access":"Confidential - IT only",'
        '"links_path":"https://tool.corp.example/admin"}}\n'
    )
    flagged = flagged_from_masters(masters)
    assert ("ENDPOINT", "https://tool.corp.example/admin") in flagged


def test_flagged_from_masters_non_public_level_masks_free_text() -> None:
    masters = (
        '{"master_type":"RULE","payload":{"security_access_level":"Restricted",'
        '"details":"internal process notes here"}}\n'
    )
    flagged = flagged_from_masters(masters)
    assert any(k == "CONFIDENTIAL" for k, _ in flagged)


def test_flagged_from_masters_public_entry_not_flagged() -> None:
    masters = (
        '{"master_type":"RULE","payload":{"security_access_level":"Public",'
        '"details":"public process notes here"}}\n'
    )
    assert flagged_from_masters(masters) == []


def test_not_public_pattern() -> None:
    for word in ("confidential", "Restricted", "INTERNAL", "secret", "private"):
        assert NOT_PUBLIC.search(word)
    assert not NOT_PUBLIC.search("public")


# --- encryption at rest ---------------------------------------------------------------------------


def test_value_stored_encrypted_not_plaintext() -> None:
    world = World()
    vault = world.vault(CTX, ring())
    secret_value = "admin@very-secret-client.example"  # noqa: S105 - an email, not a credential
    Masker(vault).mask(f"contact {secret_value} for access")
    raw = world.raw_rows()
    assert raw, "a vault entry should have been written"
    dump = repr(raw)
    assert secret_value not in dump  # the plaintext is nowhere in the stored row
    cipher_idx = VaultEntryRow.__table__.columns.keys().index("ciphertext")
    all_ciphertexts = b"".join(row[cipher_idx] for row in raw)
    assert secret_value.encode() not in all_ciphertexts


def test_value_hash_is_not_the_plaintext_or_a_plain_digest() -> None:
    world = World()
    vault = world.vault(CTX, ring())
    value = "admin@client.example"
    Masker(vault).mask(f"x {value} y")
    raw = world.raw_rows()
    cols = VaultEntryRow.__table__.columns.keys()
    value_hash = raw[0][cols.index("value_hash")]
    assert value_hash != value
    assert value_hash != hashlib.sha256(value.encode()).hexdigest()  # not a plain, unkeyed hash


def test_unmask_recovers_value_only_through_the_keyring() -> None:
    """Reading the row without the keyring (e.g. a DB dump) never recovers the value: `unmask`
    only works because `Vault.values()` holds the same `KeyRing` that sealed it."""
    world = World()
    k = ring()
    vault = world.vault(CTX, k)
    masked = Masker(vault).mask("ping admin@client.example")
    assert unmask(masked, vault) == "ping admin@client.example"
    wrong_keyring_vault = Vault(world.sessions, CTX, ring())  # a different random key
    with pytest.raises(DecryptionError):
        unmask(masked, wrong_keyring_vault)


# --- tenant isolation -----------------------------------------------------------------------------


def test_vault_repository_cross_tenant_row_is_invisible() -> None:
    world = World()
    vault_a = world.vault(CTX, ring())
    Masker(vault_a).mask("owner admin@client.example")
    with world.sessions() as session:
        other_tenant_repo = VaultRepository(session, OTHER_TENANT_CTX)
        assert other_tenant_repo.all_rows() == []  # another tenant sees nothing
        same_tenant_repo = VaultRepository(session, CTX)
        assert len(same_tenant_repo.all_rows()) == 1


def test_vault_repository_cross_project_same_tenant_is_invisible() -> None:
    world = World()
    vault_a = world.vault(CTX, ring())
    Masker(vault_a).mask("owner admin@client.example")
    with world.sessions() as session:
        other_project_repo = VaultRepository(session, SAME_TENANT_OTHER_PROJECT_CTX)
        assert other_project_repo.all_rows() == []  # another project, same tenant: still nothing


def test_same_value_different_projects_get_independent_tokens_and_blind_tags() -> None:
    """Two tenants/projects masking the same value never collide: each gets its own token, and the
    blind lookup tag itself differs (so cross-tenant row scanning cannot even match by hash)."""
    world = World()
    k = ring()
    vault_a = world.vault(CTX, k)
    vault_b = world.vault(OTHER_TENANT_CTX, k)
    token_a = vault_a.token("EMAIL", "shared@example.com")
    token_b = vault_b.token("EMAIL", "shared@example.com")
    assert token_a == "<EMAIL_1>"  # noqa: S105 - a mask token, not a credential
    assert token_b == "<EMAIL_1>"  # noqa: S105 - independent numbering per project
    raw = world.raw_rows()
    cols = VaultEntryRow.__table__.columns.keys()
    hashes = {row[cols.index("value_hash")] for row in raw}
    assert len(hashes) == 2  # the blind tag itself is scoped per tenant+project


def test_unmask_only_uses_this_projects_vault() -> None:
    world = World()
    k = ring()
    vault_a = world.vault(CTX, k)
    vault_b = world.vault(OTHER_TENANT_CTX, k)
    Masker(vault_a).mask("a@example.com")
    Masker(vault_b).mask("b@example.com")
    assert unmask("<EMAIL_1>", vault_a) == "a@example.com"
    assert unmask("<EMAIL_1>", vault_b) == "b@example.com"  # same token text, different project


# --- blind() (KeyRing) ----------------------------------------------------------------------------


def test_blind_is_deterministic_for_same_key_tenant_project_value() -> None:
    k = ring()
    t1 = k.blind(TENANT, PROJECT, "x@example.com")
    t2 = k.blind(TENANT, PROJECT, "x@example.com")
    assert t1 == t2


def test_blind_differs_across_tenant_project_or_value() -> None:
    k = ring()
    base = k.blind(TENANT, PROJECT, "x@example.com")
    assert base != k.blind(OTHER_TENANT, PROJECT, "x@example.com")
    assert base != k.blind(TENANT, OTHER_PROJECT, "x@example.com")
    assert base != k.blind(TENANT, PROJECT, "y@example.com")


def test_blind_is_not_reversible_to_the_value() -> None:
    k = ring()
    tag = k.blind(TENANT, PROJECT, "super-secret-value@example.com")
    assert "super-secret-value" not in tag
