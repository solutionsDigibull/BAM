"""Immutable recovery inventory and closure checks, never a restore/release permit.

All evidence references are nonsecret digests. Authenticity, actual bytes, live fencing,
custody and service consistency require independent adapters and isolated restore tests.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from sbam_contracts.canonical import sha256_of


def _name(value: str) -> None:
    if (
        not isinstance(value, str)
        or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value) is None
    ):
        raise ValueError("bounded nonsecret inventory identifier required")


def _digest(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"[a-f0-9]{64}", value) is None:
        raise ValueError("exact lowercase evidence digest required")


def _positive(value: int) -> None:
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise ValueError("positive bounded generation required")


def _time(value: datetime) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware inventory timestamp required")


def _identity(value: uuid.UUID) -> None:
    if not isinstance(value, uuid.UUID) or not value.int:
        raise ValueError("nonzero recovery identity required")


class Domain(StrEnum):
    BUSINESS_SQL = "BUSINESS_SQL"
    IDENTITY = "IDENTITY"
    TEMPORAL = "TEMPORAL"
    OBJECTS = "OBJECTS"
    KNOWLEDGE = "KNOWLEDGE"
    VAULT = "VAULT"
    OBSERVABILITY = "OBSERVABILITY"


class CaptureMode(StrEnum):
    DRAINED_SQL = "DRAINED_SQL"
    COORDINATED_WAL = "COORDINATED_WAL"
    BACKUP_API = "BACKUP_API"
    ALL_HANDLES_STOPPED = "ALL_HANDLES_STOPPED"
    IMMUTABLE_VERSIONS = "IMMUTABLE_VERSIONS"


class KeyDomain(StrEnum):
    APP_CIPHERTEXT = "APP_CIPHERTEXT"
    INFRA_CUSTODY = "INFRA_CUSTODY"
    OTP_DELIVERY = "OTP_DELIVERY"
    SESSION_SIGNING = "SESSION_SIGNING"
    IDP_SIGNING = "IDP_SIGNING"
    BACKUP_ENCRYPTION = "BACKUP_ENCRYPTION"


@dataclass(frozen=True, slots=True, order=True)
class KeyVersion:
    domain: KeyDomain
    version: str

    def __post_init__(self) -> None:
        if not isinstance(self.domain, KeyDomain):
            raise ValueError("explicit key compatibility domain required")
        _name(self.version)


@dataclass(frozen=True, slots=True)
class StoreSnapshot:
    store_id: str
    domain: Domain
    source_instance: uuid.UUID
    source_generation: int
    engine_version: str
    mode: CaptureMode
    checkpoint_ref: str  # digest of inventory/LSN-or-drain receipt, never a credential/path
    content_inventory_ref: str  # digest binding exact versions/hashes/holds/metadata
    dependencies: tuple[str, ...]
    key_versions: tuple[KeyVersion, ...]

    def __post_init__(self) -> None:
        _name(self.store_id)
        _name(self.engine_version)
        _identity(self.source_instance)
        _positive(self.source_generation)
        _digest(self.checkpoint_ref)
        _digest(self.content_inventory_ref)
        if not isinstance(self.domain, Domain) or not isinstance(self.mode, CaptureMode):
            raise ValueError("explicit store domain and capture mode required")
        if not isinstance(self.dependencies, tuple) or len(self.dependencies) > 128:
            raise ValueError("bounded immutable dependency inventory required")
        for dependency in self.dependencies:
            _name(dependency)
        if (
            len(set(self.dependencies)) != len(self.dependencies)
            or self.store_id in self.dependencies
        ):
            raise ValueError("duplicate/self dependency refused")
        if (
            not isinstance(self.key_versions, tuple)
            or len(self.key_versions) > 128
            or any(not isinstance(key, KeyVersion) for key in self.key_versions)
            or len(set(self.key_versions)) != len(self.key_versions)
        ):
            raise ValueError("bounded unique typed key-version inventory required")
        if self.domain is Domain.KNOWLEDGE and self.mode not in (
            CaptureMode.BACKUP_API,
            CaptureMode.ALL_HANDLES_STOPPED,
        ):
            raise ValueError("embedded store requires supported API or closure of every handle")
        if self.domain is Domain.OBJECTS and self.mode not in (
            CaptureMode.IMMUTABLE_VERSIONS,
            CaptureMode.ALL_HANDLES_STOPPED,
            CaptureMode.BACKUP_API,
        ):
            raise ValueError("objects require a versioned or quiesced capture")


@dataclass(frozen=True, slots=True)
class HighWater:
    """External durable ledger coordinates, not authorization or SQL snapshot state."""

    ledger_id: uuid.UUID
    recovery_epoch: int
    revocation_sequence: int
    deletion_sequence: int

    def __post_init__(self) -> None:
        _identity(self.ledger_id)
        _positive(self.recovery_epoch)
        for value in (self.revocation_sequence, self.deletion_sequence):
            if type(value) is not int or not 0 <= value <= 2**63 - 1:
                raise ValueError("nonnegative bounded external sequence required")

    def covers(self, older: "HighWater") -> bool:
        return (
            self.ledger_id == older.ledger_id
            and self.recovery_epoch >= older.recovery_epoch
            and self.revocation_sequence >= older.revocation_sequence
            and self.deletion_sequence >= older.deletion_sequence
        )


@dataclass(frozen=True, slots=True)
class RecoveryManifest:
    recovery_id: uuid.UUID
    created_at: datetime
    release_sha: str
    schema_revision: str
    boundary_ref: str  # cross-store closure/reconciliation plan receipt digest
    external_high_water: HighWater
    required_store_ids: tuple[str, ...]  # exact configured inventory, including vendor DBs
    stores: tuple[StoreSnapshot, ...]

    def __post_init__(self) -> None:
        _identity(self.recovery_id)
        _time(self.created_at)
        if (
            not isinstance(self.release_sha, str)
            or re.fullmatch(r"[a-f0-9]{40}", self.release_sha) is None
        ):
            raise ValueError("immutable source release SHA required")
        _name(self.schema_revision)
        _digest(self.boundary_ref)
        if not isinstance(self.external_high_water, HighWater):
            raise ValueError("external high-water inventory required")
        if (
            not isinstance(self.required_store_ids, tuple)
            or not 1 <= len(self.required_store_ids) <= 128
            or not isinstance(self.stores, tuple)
            or not 1 <= len(self.stores) <= 128
            or any(not isinstance(store, StoreSnapshot) for store in self.stores)
        ):
            raise ValueError("bounded immutable store inventory required")
        for store_id in self.required_store_ids:
            _name(store_id)
        if len(set(self.required_store_ids)) != len(self.required_store_ids):
            raise ValueError("duplicate required store refused")
        ids = [store.store_id for store in self.stores]
        if len(set(ids)) != len(ids) or set(ids) != set(self.required_store_ids):
            raise ValueError("missing, duplicated or unconfigured store refused")
        required = set(Domain) - {Domain.OBSERVABILITY}
        if not required <= {store.domain for store in self.stores}:
            raise ValueError("authoritative domain missing from recovery inventory")
        self.restore_order()  # reject dangling references and cycles before serialization

    def restore_order(self) -> tuple[str, ...]:
        """Deterministic dependency layers; not an executable restore authorization."""
        pending = {store.store_id: set(store.dependencies) for store in self.stores}
        if any(not dependencies <= pending.keys() for dependencies in pending.values()):
            raise ValueError("unresolved restore dependency")
        result: list[str] = []
        while pending:
            ready = sorted(key for key, dependencies in pending.items() if not dependencies)
            if not ready:
                raise ValueError("cyclic restore dependency")
            result.extend(ready)
            for key in ready:
                del pending[key]
            for dependencies in pending.values():
                dependencies.difference_update(ready)
        return tuple(result)

    def digest(self) -> str:
        """Shared canonical hash of metadata; not evidence authenticity or secret custody."""
        water = self.external_high_water
        return sha256_of(
            {
                "format": "bam.recovery-manifest/v1",
                "recovery_id": str(self.recovery_id),
                "created_at": self.created_at.astimezone(UTC).isoformat(),
                "release_sha": self.release_sha,
                "schema_revision": self.schema_revision,
                "boundary_ref": self.boundary_ref,
                "external_high_water": [
                    str(water.ledger_id),
                    str(water.recovery_epoch),
                    str(water.revocation_sequence),
                    str(water.deletion_sequence),
                ],
                "required_store_ids": sorted(self.required_store_ids),
                "stores": [
                    {
                        "store_id": store.store_id,
                        "domain": store.domain.value,
                        "source_instance": str(store.source_instance),
                        "source_generation": str(store.source_generation),
                        "engine_version": store.engine_version,
                        "mode": store.mode.value,
                        "checkpoint_ref": store.checkpoint_ref,
                        "content_inventory_ref": store.content_inventory_ref,
                        "dependencies": sorted(store.dependencies),
                        "key_versions": [
                            [key.domain.value, key.version] for key in sorted(store.key_versions)
                        ],
                    }
                    for store in sorted(self.stores, key=lambda item: item.store_id)
                ],
            }
        )


def reconciliation_requirements(
    manifest: RecoveryManifest,
    current_external: HighWater,
    available_keys: frozenset[KeyVersion],
) -> tuple[str, ...]:
    """Offline preflight gaps only. Empty means metadata-compatible, NEVER safe to release.

    Caller must independently authenticate the external ledger/key inventory. No value
    here attests drainage, actor grants, retained deletion, restored bytes or live custody.
    """
    if not isinstance(available_keys, frozenset) or any(
        not isinstance(key, KeyVersion) for key in available_keys
    ):
        raise ValueError("explicit immutable key availability inventory required")
    if not isinstance(current_external, HighWater):
        raise ValueError("explicit external high-water inventory required")
    gaps: set[str] = set()
    captured = manifest.external_high_water
    if not current_external.covers(captured):
        gaps.add("EXTERNAL_HIGH_WATER_INCOMPATIBLE")
    else:
        if current_external.revocation_sequence > captured.revocation_sequence:
            gaps.add("REPLAY_REVOCATIONS")
        if current_external.deletion_sequence > captured.deletion_sequence:
            gaps.add("REPLAY_DELETIONS_AND_HOLDS")
        if current_external.recovery_epoch <= captured.recovery_epoch:
            gaps.add("ADVANCE_EXTERNAL_RECOVERY_EPOCH")
    for store in manifest.stores:
        for key in store.key_versions:
            if key not in available_keys:
                gaps.add(
                    "MISSING_KEY_VERSION:"
                    + store.store_id
                    + ":"
                    + key.domain.value
                    + ":"
                    + key.version
                )
    return tuple(sorted(gaps))
