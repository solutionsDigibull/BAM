"""Current metadata coverage and strict label/key handling, without SQL/blob access."""

import importlib
import importlib.util
import pkgutil
import uuid

import pytest
import sbam_api
from sbam_api.db.base import Base
from sbam_api.storage.source_catalog import (
    BLOB_SOURCES,
    JSON_CARRIERS,
    SEMANTIC_POINTERS,
    Form,
    HandlingLabel,
    SourceScope,
    UnresolvedSourceError,
    Visibility,
    candidate_keys,
    coverage_issues,
    required_handling,
    source_for,
)
from sqlalchemy import JSON, Column, MetaData, Table, Uuid

A, B, PA, PB, UA, UB = (uuid.UUID(int=i) for i in range(1, 7))
HASH = "a" * 64
KEY = f"{A}/{PA}/uploads/{HASH}"


def load_models() -> None:
    for entry in pkgutil.iter_modules(sbam_api.__path__):
        if entry.ispkg and importlib.util.find_spec(f"sbam_api.{entry.name}.models"):
            importlib.import_module(f"sbam_api.{entry.name}.models")


def test_catalog_t01_current_discovered_columns_and_all_declared_locators_match() -> None:
    load_models()
    assert coverage_issues(Base.metadata) == ()
    assert len(BLOB_SOURCES) == len({(spec.table, spec.column) for spec in BLOB_SOURCES})
    for spec in BLOB_SOURCES:
        assert spec.owner_column is None  # legacy created_by is not a private owner UUID
    assert all((table, column) in JSON_CARRIERS for table, column, *_ in SEMANTIC_POINTERS)


def test_catalog_t02_new_json_and_key_columns_are_coverage_gaps() -> None:
    metadata = MetaData(schema="sbam")
    Table(
        "new_source",
        metadata,
        Column("id", Uuid, primary_key=True),
        Column("unexpected_json", JSON),
        Column("new_storage_key", Uuid),
    )
    issues = coverage_issues(metadata)
    assert "new_source.unexpected_json:UNCLASSIFIED" in issues
    assert "new_source.new_storage_key:UNCLASSIFIED" in issues


def test_catalog_t03_exact_source_scope_and_raw_hash_binding() -> None:
    row = {"tenant_id": A, "project_id": PA, "storage_key": KEY, "sha256": HASH}
    assert candidate_keys("document_versions", "storage_key", row) == (KEY,)
    for values in ({"tenant_id": B}, {"project_id": PB}, {"sha256": "b" * 64}):
        with pytest.raises(UnresolvedSourceError):
            candidate_keys("document_versions", "storage_key", row | values)


def test_catalog_t04_tenant_master_sentinel_is_not_real_project_or_wildcard() -> None:
    key = f"{A}/{uuid.UUID(int=0)}/uploads/{HASH}"
    row: dict[str, object] = {
        "tenant_id": A,
        "project_id": None,
        "storage_key": key,
        "sha256": HASH,
    }
    assert source_for("master_documents", "storage_key").scope is SourceScope.TENANT_OR_PROJECT
    assert candidate_keys("master_documents", "storage_key", row) == (key,)
    for values in ({"project_id": PA}, {"project_id": uuid.UUID(int=0)}, {"storage_key": KEY}):
        with pytest.raises(UnresolvedSourceError):
            candidate_keys("master_documents", "storage_key", row | values)


def test_catalog_t05_derived_and_bundle_hashes_are_not_parent_file_or_manifest_hash() -> None:
    assert source_for("document_versions", "derived_md_key").content_sha256_column is None
    assert source_for("code_attempts", "bundle_key").content_sha256_column is None
    assert source_for("test_datasets", "files_keys").content_sha256_column is None
    row = {"tenant_id": A, "project_id": PA, "derived_md_key": KEY, "sha256": "b" * 64}
    assert candidate_keys("document_versions", "derived_md_key", row) == (KEY,)


@pytest.mark.parametrize(
    "slot",
    [
        ("audit_log", "after"),
        ("master_snapshots", "documents"),
        ("assistant_threads", "messages"),
        ("workflow_manifests", "manifest"),
    ],
)
def test_catalog_t06_semantic_json_never_becomes_arbitrary_key_access(
    slot: tuple[str, str],
) -> None:
    assert source_for(*slot).form is Form.SEMANTIC_JSON
    with pytest.raises(UnresolvedSourceError, match="typed guarded"):
        candidate_keys(*slot, {"tenant_id": A, "project_id": PA, slot[1]: {"storage_key": KEY}})


def test_catalog_t07_private_thread_owner_is_explicit_but_text_is_not_attachment() -> None:
    source = source_for("assistant_threads", "messages")
    assert source.scope is SourceScope.PRIVATE_ACTOR and source.owner_column == "user_id"
    with pytest.raises(UnresolvedSourceError):
        source_for("documents", "created_by")


def test_catalog_t08_lists_validate_every_key_without_silent_partial_results() -> None:
    row = {"tenant_id": A, "project_id": PA, "files_keys": [KEY]}
    assert candidate_keys("test_datasets", "files_keys", row) == (KEY,)
    for values in ([KEY, "https://example.test/token"], KEY, [KEY] * 1025):
        with pytest.raises(UnresolvedSourceError):
            candidate_keys("test_datasets", "files_keys", row | {"files_keys": values})


def test_catalog_t09_missing_source_slot_or_scope_is_not_empty_or_repaired() -> None:
    with pytest.raises(UnresolvedSourceError):
        candidate_keys("artifacts", "storage_key", {"tenant_id": A, "project_id": PA})
    with pytest.raises(UnresolvedSourceError):
        candidate_keys(
            "artifacts", "storage_key", {"storage_key": KEY, "tenant_id": str(A), "project_id": PA}
        )
    assert candidate_keys("workflow_schemas", "storage_key", {"storage_key": None}) == ()


def test_catalog_t10_private_lineage_cannot_become_project_shared() -> None:
    project = HandlingLabel(A, Visibility.PROJECT, PA)
    private = HandlingLabel(A, Visibility.USER_PRIVATE, PA, UA)
    assert required_handling((project, private)) == private
    assert required_handling((HandlingLabel(A, Visibility.TENANT), project)) == project


@pytest.mark.parametrize(
    "other",
    [
        HandlingLabel(B, Visibility.PROJECT, PB),
        HandlingLabel(A, Visibility.PROJECT, PB),
        HandlingLabel(A, Visibility.USER_PRIVATE, PA, UB),
        HandlingLabel(A, Visibility.UNKNOWN),
    ],
)
def test_catalog_t11_unknown_cross_scope_or_multi_owner_requires_review(
    other: HandlingLabel,
) -> None:
    with pytest.raises(UnresolvedSourceError):
        required_handling((HandlingLabel(A, Visibility.USER_PRIVATE, PA, UA), other))


def test_catalog_t12_private_owner_cannot_be_inferred_or_attached_to_project_label() -> None:
    with pytest.raises(ValueError):
        HandlingLabel(A, Visibility.USER_PRIVATE, PA)
    with pytest.raises(ValueError):
        HandlingLabel(A, Visibility.PROJECT, PA, UA)
    with pytest.raises(UnresolvedSourceError):
        required_handling(())
