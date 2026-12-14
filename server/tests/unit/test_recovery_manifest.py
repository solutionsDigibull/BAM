from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest
from sbam_api.recovery.manifest import (
    CaptureMode,
    Domain,
    HighWater,
    KeyDomain,
    KeyVersion,
    RecoveryManifest,
    StoreSnapshot,
    reconciliation_requirements,
)

LEDGER = UUID(int=101)
STAMP = datetime(2026, 12, 5, 1, 2, 3, tzinfo=UTC)
BACKUP = KeyVersion(KeyDomain.BACKUP_ENCRYPTION, "repository-v2")
OTP = KeyVersion(KeyDomain.OTP_DELIVERY, "v1")
JWT = KeyVersion(KeyDomain.SESSION_SIGNING, "v1")
WATER = HighWater(LEDGER, 4, 20, 12)


def snapshot(domain: Domain, name: str | None = None) -> StoreSnapshot:
    return StoreSnapshot(
        name or domain.value.lower(),
        domain,
        UUID(int=201),
        7,
        "engine-16.15",
        CaptureMode.ALL_HANDLES_STOPPED,
        "a" * 64,
        "b" * 64,
        (),
        (BACKUP,),
    )


def manifest() -> RecoveryManifest:
    stores = tuple(snapshot(domain) for domain in Domain if domain is not Domain.OBSERVABILITY)
    return RecoveryManifest(
        UUID(int=301),
        STAMP,
        "c" * 40,
        "0092",
        "d" * 64,
        WATER,
        tuple(store.store_id for store in stores),
        stores,
    )


def test_d12_t01_manifest_digest_is_inventory_order_independent_but_content_bound() -> None:
    source = manifest()
    reordered = replace(
        source, stores=source.stores[::-1], required_store_ids=source.required_store_ids[::-1]
    )
    assert source.digest() == reordered.digest()
    changed = replace(source.stores[0], content_inventory_ref="e" * 64)
    assert replace(source, stores=(changed, *source.stores[1:])).digest() != source.digest()
    assert replace(source, release_sha="f" * 40).digest() != source.digest()
    assert (
        replace(source, external_high_water=HighWater(LEDGER, 4, 21, 12)).digest()
        != source.digest()
    )
    assert "repository-v2" not in source.digest()


def test_d12_t02_dependency_order_places_parents_first_and_rejects_cycle_or_missing() -> None:
    source = manifest()
    stores = list(source.stores)
    stores[0] = replace(stores[0], dependencies=(stores[-1].store_id,))
    valid = replace(source, stores=tuple(stores))
    order = valid.restore_order()
    assert order.index(stores[-1].store_id) < order.index(stores[0].store_id)
    stores[-1] = replace(stores[-1], dependencies=(stores[0].store_id,))
    with pytest.raises(ValueError, match="cyclic"):
        replace(source, stores=tuple(stores))
    with pytest.raises(ValueError, match="unresolved"):
        replace(
            source,
            stores=(replace(source.stores[0], dependencies=("missing",)), *source.stores[1:]),
        )


@pytest.mark.parametrize(
    "domain", [domain for domain in Domain if domain is not Domain.OBSERVABILITY]
)
def test_d12_t03_no_authoritative_domain_can_silently_disappear(domain: Domain) -> None:
    source = manifest()
    stores = tuple(store for store in source.stores if store.domain is not domain)
    with pytest.raises(ValueError, match="authoritative domain"):
        replace(source, stores=stores, required_store_ids=tuple(store.store_id for store in stores))


def test_d12_t04_vendor_database_inventory_is_exact_not_one_database_per_domain() -> None:
    source = manifest()
    visibility = snapshot(Domain.TEMPORAL, "temporal-visibility")
    configured = replace(
        source,
        required_store_ids=(*source.required_store_ids, visibility.store_id),
        stores=(*source.stores, visibility),
    )
    with pytest.raises(ValueError, match="unconfigured store"):
        replace(configured, stores=source.stores)
    with pytest.raises(ValueError, match="unconfigured store"):
        replace(source, stores=(*source.stores, visibility))
    with pytest.raises(ValueError, match="duplicated"):
        replace(source, stores=(*source.stores[:-1], source.stores[0]))


def test_d12_t05_restored_old_sql_epoch_is_not_current_external_fence() -> None:
    source = manifest()
    assert reconciliation_requirements(source, WATER, frozenset({BACKUP})) == (
        "ADVANCE_EXTERNAL_RECOVERY_EPOCH",
    )
    assert reconciliation_requirements(
        source, HighWater(LEDGER, 5, 21, 13), frozenset({BACKUP})
    ) == (
        "REPLAY_DELETIONS_AND_HOLDS",
        "REPLAY_REVOCATIONS",
    )
    # An advanced epoch alone does not prove old jobs/drain/current grants or successful replay.
    assert (
        reconciliation_requirements(source, HighWater(LEDGER, 5, 20, 12), frozenset({BACKUP})) == ()
    )


@pytest.mark.parametrize(
    "current",
    [
        HighWater(UUID(int=102), 9, 99, 99),
        HighWater(LEDGER, 3, 20, 12),
        HighWater(LEDGER, 9, 19, 12),
        HighWater(LEDGER, 9, 20, 11),
    ],
)
def test_d12_t06_wrong_ledger_or_any_highwater_regression_refuses_compatibility(
    current: HighWater,
) -> None:
    assert reconciliation_requirements(manifest(), current, frozenset({BACKUP})) == (
        "EXTERNAL_HIGH_WATER_INCOMPATIBLE",
    )


def test_d12_t07_otp_key_does_not_supply_session_key_of_same_version() -> None:
    source = manifest()
    changed = replace(source.stores[0], key_versions=(OTP, JWT, BACKUP))
    source = replace(source, stores=(changed, *source.stores[1:]))
    gaps = reconciliation_requirements(
        source, HighWater(LEDGER, 5, 20, 12), frozenset({BACKUP, OTP})
    )
    assert gaps == ("MISSING_KEY_VERSION:business_sql:SESSION_SIGNING:v1",)
    assert (
        reconciliation_requirements(
            source, HighWater(LEDGER, 5, 20, 12), frozenset({BACKUP, OTP, JWT})
        )
        == ()
    )


@pytest.mark.parametrize(
    "mode", [CaptureMode.DRAINED_SQL, CaptureMode.COORDINATED_WAL, CaptureMode.IMMUTABLE_VERSIONS]
)
def test_d12_t08_embedded_store_requires_backup_api_or_every_handle_closed(
    mode: CaptureMode,
) -> None:
    with pytest.raises(ValueError, match="every handle"):
        replace(snapshot(Domain.KNOWLEDGE), mode=mode)


def test_d12_t09_timezones_normalize_without_losing_fractional_precision() -> None:
    source = manifest()
    assert (
        source.digest()
        == replace(
            source, created_at=STAMP.astimezone(timezone(timedelta(hours=5, minutes=30)))
        ).digest()
    )
    assert source.digest() != replace(source, created_at=STAMP + timedelta(microseconds=1)).digest()
    with pytest.raises(ValueError, match="aware"):
        replace(source, created_at=STAMP.replace(tzinfo=None))


def test_d12_t10_secret_paths_urls_and_unbounded_free_text_not_manifest_identifiers() -> None:
    for value in (
        "https://example.invalid/key?credential=value",
        "/srv/private/key",
        "v1\nprivate",
        "a" * 129,
    ):
        with pytest.raises(ValueError, match="nonsecret"):
            KeyVersion(KeyDomain.INFRA_CUSTODY, value)
    with pytest.raises(ValueError, match="digest"):
        replace(snapshot(Domain.BUSINESS_SQL), checkpoint_ref="/backup/filename")


def test_d12_t11_external_sequences_remain_exact_beyond_float_integer_precision() -> None:
    source = manifest()
    a = replace(source, external_high_water=HighWater(LEDGER, 2**63 - 1, 2**63 - 2, 2**63 - 2))
    b = replace(a, external_high_water=HighWater(LEDGER, 2**63 - 1, 2**63 - 1, 2**63 - 2))
    assert a.digest() != b.digest()
    for bad in (True, -1, 2**63):
        with pytest.raises(ValueError):
            HighWater(LEDGER, 4, bad, 0)


def test_d12_t12_input_collections_and_dependencies_are_immutable_and_unambiguous() -> None:
    source = manifest()
    with pytest.raises(ValueError, match="duplicate/self"):
        replace(source.stores[0], dependencies=(source.stores[0].store_id,))
    with pytest.raises(ValueError, match="duplicate/self"):
        replace(source.stores[0], dependencies=("identity", "identity"))
    with pytest.raises(ValueError, match="unique typed"):
        replace(source.stores[0], key_versions=(BACKUP, BACKUP))
    with pytest.raises(ValueError, match="duplicate required"):
        replace(
            source, required_store_ids=(*source.required_store_ids, source.required_store_ids[0])
        )
