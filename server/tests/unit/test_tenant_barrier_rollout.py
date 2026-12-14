"""Batch admission stays deny-first, deterministic and separate from runtime activation."""

from dataclasses import replace
from unittest.mock import Mock

import pytest
from sbam_api.tenancy.tenant_barrier_rollout import (
    TenantBarrierBatch,
    apply_tenant_barrier_batch,
    prepare_tenant_barrier_batch,
)
from sbam_api.tenancy.tenant_policy_repository import TenantPolicyTarget

TARGET = TenantPolicyTarget("sbam", "projects")
BATCH = TenantBarrierBatch("owned_synthetic", 12, (TARGET,), "a" * 64)


@pytest.mark.parametrize(
    "targets",
    [(), (TARGET,) * 9, (TARGET, TARGET), (TARGET, TenantPolicyTarget("sbam", "artifacts"))],
)
def test_batch_t01_empty_oversize_duplicate_or_noncanonical_refuses(
    targets: tuple[TenantPolicyTarget, ...],
) -> None:
    with pytest.raises(ValueError):
        replace(BATCH, targets=targets)


@pytest.mark.parametrize(
    "table",
    [
        "users",
        "tenant_principal_bindings",
        "global_principals",
        "runtime_registries",
        "expense_postings",
    ],
)
def test_batch_t02_authority_platform_or_unclassified_target_refuses(table: str) -> None:
    with pytest.raises((ValueError, LookupError)):
        replace(BATCH, targets=(TenantPolicyTarget("sbam", table),))


def test_batch_t03_wrong_locator_refuses_before_any_sql() -> None:
    with pytest.raises(ValueError):
        replace(BATCH, targets=(TenantPolicyTarget("sbam", "projects", "id"),))


@pytest.mark.parametrize(
    "changes",
    [
        {"writers_drained": 1},
        {"database_oid": True},
        {"fingerprint": "not-a-hash"},
        {"review_reference": "x" * 129},
    ],
)
def test_batch_t04_malformed_metadata_refuses(changes: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        replace(BATCH, **changes)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "batch",
    [BATCH, replace(BATCH, writers_drained=True), replace(BATCH, review_reference="reviewed")],
)
def test_batch_t05_no_drain_or_no_review_cannot_touch_connection(batch: TenantBarrierBatch) -> None:
    connection = Mock()
    with pytest.raises(ValueError, match="drain"):
        apply_tenant_barrier_batch(connection, batch)
    assert connection.mock_calls == []


def test_batch_t06_explicit_transaction_required_for_preparation() -> None:
    connection = Mock()
    connection.dialect.name = "postgresql"
    connection.in_transaction.return_value = False
    with pytest.raises(ValueError, match="explicit"):
        prepare_tenant_barrier_batch(connection, (TARGET,))
    connection.exec_driver_sql.assert_not_called()


def test_batch_t07_sqlite_cannot_prepare_maintenance_rollout() -> None:
    connection = Mock()
    connection.dialect.name = "sqlite"
    with pytest.raises(ValueError, match="PostgreSQL"):
        prepare_tenant_barrier_batch(connection, (TARGET,))
    connection.exec_driver_sql.assert_not_called()


@pytest.mark.parametrize(
    "acknowledged",
    [
        (TARGET, TARGET),
        (TenantPolicyTarget("sbam", "artifacts"),),
        (TenantPolicyTarget("sbam", "projects", "id"),),
        [TARGET],
    ],
)
def test_batch_t08_deny_all_acknowledgement_is_exact_per_target(acknowledged: object) -> None:
    with pytest.raises(ValueError):
        replace(BATCH, deny_all_acknowledged=acknowledged)  # type: ignore[arg-type]
