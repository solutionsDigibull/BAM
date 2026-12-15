"""Relational object-source catalogue and conservative handling labels; never authorization.

No SQL/blob I/O, migration, dereference of arbitrary JSON/text, or exposure grants. Candidate
keys remain untrusted inventory until current authority, publication and byte checks succeed.
"""

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import JSON, MetaData
from sqlalchemy.types import TypeDecorator

from sbam_api.storage.base import InvalidStorageKey, parse_key


class UnresolvedSourceError(ValueError):
    """Unknown source, semantic JSON or invalid metadata; no implicit visibility/repair."""


class SourceScope(StrEnum):
    PROJECT = "PROJECT"
    TENANT_OR_PROJECT = "TENANT_OR_PROJECT"
    PRIVATE_ACTOR = "PRIVATE_ACTOR"
    UNRESOLVED = "UNRESOLVED"


class Form(StrEnum):
    KEY = "KEY"
    KEY_LIST = "KEY_LIST"
    SEMANTIC_JSON = "SEMANTIC_JSON"


@dataclass(frozen=True, slots=True)
class SourceSpec:
    table: str
    column: str
    form: Form = Form.KEY
    scope: SourceScope = SourceScope.PROJECT
    tenant_column: str | None = "tenant_id"
    project_column: str | None = "project_id"
    owner_column: str | None = None
    content_sha256_column: str | None = None  # bytes hash, never manifest/file-map/dataset hash
    size_column: str | None = None
    mime_column: str | None = None
    scan_column: str | None = None
    publication_column: str | None = None
    parent_slot: str | None = None  # descriptive lineage requirement, not a claimed SQL FK


BLOB_SOURCES = (
    SourceSpec(
        "artifacts",
        "storage_key",
        content_sha256_column="sha256",
        size_column="size",
        mime_column="content_type",
        publication_column="is_frozen",
    ),
    SourceSpec(
        "document_versions",
        "storage_key",
        content_sha256_column="sha256",
        size_column="size",
        mime_column="mime",
        scan_column="scan_status",
        publication_column="state",
        parent_slot="document_versions.document_id -> documents.id",
    ),
    SourceSpec(
        "document_versions",
        "derived_md_key",
        scan_column="scan_status",
        publication_column="state",
        parent_slot="document_versions.storage_key",
    ),
    SourceSpec(
        "document_versions",
        "derived_json_key",
        scan_column="scan_status",
        publication_column="state",
        parent_slot="document_versions.storage_key",
    ),
    SourceSpec(
        "master_documents",
        "storage_key",
        scope=SourceScope.TENANT_OR_PROJECT,
        content_sha256_column="sha256",
        size_column="size",
        mime_column="mime",
        scan_column="scan_status",
        publication_column="parse_status",
    ),
    SourceSpec(
        "master_documents",
        "derived_md_key",
        scope=SourceScope.TENANT_OR_PROJECT,
        scan_column="scan_status",
        publication_column="parse_status",
        parent_slot="master_documents.storage_key",
    ),
    SourceSpec(
        "master_documents",
        "derived_json_key",
        scope=SourceScope.TENANT_OR_PROJECT,
        scan_column="scan_status",
        publication_column="parse_status",
        parent_slot="master_documents.storage_key",
    ),
    SourceSpec(
        "code_attempts",
        "bundle_key",
        publication_column="status",
        parent_slot="code_attempts.manifest_id",
    ),
    SourceSpec(
        "knowledge_versions",
        "okf_bundle_key",
        content_sha256_column="okf_sha256",
        publication_column="state",
        parent_slot="knowledge_sources.document_version_id",
    ),
    SourceSpec(
        "sow_exports",
        "storage_key",
        content_sha256_column="sha256",
        size_column="size",
        publication_column="status",
        parent_slot="sow_exports.sow_version_id",
    ),
    SourceSpec(
        "workflow_schemas",
        "storage_key",
        content_sha256_column="sha256",
        publication_column="status",
        parent_slot="workflow_schemas.source_document_id",
    ),
    *(
        SourceSpec(
            "sandbox_runs",
            name,
            publication_column="status",
            parent_slot="sandbox_runs.code_attempt_id",
        )
        for name in ("egress_log_key", "outputs_key", "logs_key")
    ),
    SourceSpec(
        "test_runs",
        "report_key",
        publication_column="state",
        parent_slot="test_runs.sandbox_run_id",
    ),
    *(
        SourceSpec(
            "test_datasets", name, form=Form.KEY_LIST, parent_slot="test_datasets.sub_skill_id"
        )
        for name in ("files_keys", "mocks_keys")
    ),
)

# Every current JSON carrier is explicitly guarded, including cells with no known object
# pointer. A new JSON column is a coverage gap; a new nested shape is NOT permission to fetch.
_JSON = """
account_approvals:request_snapshot assistant_threads:messages audit_log:before,after
admission_policy_snapshots:policy_document
certifications:evidence code_attempts:bodies,llm_call_ids,findings,files
 dispatch_price_bindings:attribution document_versions:parse_report,relevance email_outbox:context
expense_conflicts:claimed_attribution,payload expense_events:attribution
filetype_row_versions:payload
 gate_results:findings identity_provisioning_operations:request_snapshot
 knowledge_versions:coverage,verification
llm_calls:context_manifest,output llm_derivatives:output macro_skills:sow_refs,validation_errors
master_documents:parse_report master_entry_versions:payload master_lists:headers,rows
master_snapshots:entries,documents notification_outbox:payload project_connections:test_config
project_token_caps:raised_builds projects:domain_tags registered_workflows:tools,ui_bundle rule_settings:doc
runtime_registry_packages:top_level_modules sandbox_runs:summary
sow_impacts:report,affected_sub_skill_ids
sow_versions:structured,content_tiptap,verification
sub_skill_edits:old,new sub_skill_manifests:manifest
sub_skills:isatvon,sow_refs,validation_errors tenant_licenses:rows tenant_srim_defaults:defaults
 tenant_system_settings:rows test_cases:input,initial_state,state_script,expected_output,assertions
 test_runs:results usage_conflicts:payload usage_observations:payload usage_price_versions:payload
workflow_manifests:manifest workflow_schemas:tables,findings
"""
JSON_CARRIERS = frozenset(
    (table, column)
    for item in _JSON.split()
    for table, columns in (item.split(":"),)
    for column in columns.split(",")
)
# Evidence-backed semantic slots. These paths are inventory/resolver requirements,
# NOT direct extraction rules or assertions that audit.entity_id/JSON IDs are FKs.
SEMANTIC_POINTERS = (
    (
        "master_snapshots",
        "documents",
        "[].derived_md_key",
        None,
        None,
        "sbam_contracts.masters_api.SnapshotDocument; resolve original master document scope",
    ),
    (
        "audit_log",
        "after",
        "tar_key",
        "action",
        "workflow_ui_built",
        "sbam_api.builds.workflow_ui.WorkflowUiRecord; resolve workflow entity scope",
    ),
    (
        "audit_log",
        "after",
        "tar_key",
        "action",
        "workflow_server_built",
        "sbam_api.builds.workflow_server.WorkflowServerRecord; resolve workflow entity scope",
    ),
    (
        "audit_log",
        "after",
        "pending_key",
        "action",
        "MASTERS_SCAN_ACCEPTED",
        "sbam_contracts.masters_scan.MastersScanInput; resolve scan/tenant-master scope",
    ),
    (
        "audit_log",
        "after",
        "report_key",
        "action",
        "MASTERS_SCAN_DONE",
        "sbam_api.masters.scans; resolve source scan and exact terminal outcome",
    ),
)
NON_OBJECT_FIELDS = frozenset(tuple(item.split(".")) for item in """
account_approvals.idempotency_key audit_log.idempotency_key email_outbox.idempotency_key
customer_session_challenges.context_key customer_session_leases.context_key
customer_session_operations.context_key global_security_operations.request_key
platform_operations.request_key platform_operations.result
expense_conflicts.economic_key expense_events.economic_key usage_conflicts.external_event_key
usage_observations.external_event_key llm_derivatives.cache_key llm_inflight.cache_key
documents.archive_path upload_reservations.relative_path
admission_invocations.logical_command_key scoped_quota_reservations.scope_key
scoped_quota_events.scope_key
""".split())
SOURCES = {(spec.table, spec.column): spec for spec in BLOB_SOURCES}
if len(SOURCES) != len(BLOB_SOURCES):
    raise RuntimeError("duplicate object source slot")


def source_for(table: str, column: str) -> SourceSpec:
    if (table, column) in SOURCES:
        return SOURCES[table, column]
    if (table, column) in JSON_CARRIERS:
        private = table == "assistant_threads" and column == "messages"
        return SourceSpec(
            table,
            column,
            Form.SEMANTIC_JSON,
            SourceScope.PRIVATE_ACTOR if private else SourceScope.UNRESOLVED,
            project_column="project_id" if private else None,
            owner_column="user_id" if private else None,
        )
    raise UnresolvedSourceError("unmapped object source slot")


def coverage_issues(metadata: MetaData) -> tuple[str, ...]:
    known = set(SOURCES) | JSON_CARRIERS | NON_OBJECT_FIELDS
    issues: list[str] = []
    present = {
        (table.name, column.name)
        for table in metadata.tables.values()
        if table.schema == "sbam"
        for column in table.columns
    }
    for table in metadata.tables.values():
        if table.schema != "sbam":
            continue
        for column in table.columns:
            dtype = column.type
            structured = isinstance(dtype, JSON) or (
                isinstance(dtype, TypeDecorator) and isinstance(dtype.impl, JSON)
            )
            if (structured or column.name.endswith(("_key", "_keys", "_path"))) and (
                table.name,
                column.name,
            ) not in known:
                issues.append(table.name + "." + column.name + ":UNCLASSIFIED")
    for table_name, column_name in sorted(known - present):
        issues.append(table_name + "." + column_name + ":MISSING")
    for spec in BLOB_SOURCES:
        for name in (
            spec.tenant_column,
            spec.project_column,
            spec.owner_column,
            spec.content_sha256_column,
            spec.size_column,
            spec.mime_column,
            spec.scan_column,
            spec.publication_column,
        ):
            if name is not None and (spec.table, name) not in present:
                issues.append(spec.table + "." + name + ":MISSING_LOCATOR")
    return tuple(sorted(issues))


def candidate_keys(table: str, column: str, row: Mapping[str, object]) -> tuple[str, ...]:
    """Inventory candidates only; no grant, source publication, dereference or blob read.

    Opaque JSON needs its existing typed contract AND guarded source resolution; never infer
    ownership from a key/hash, audit actor string, created_by or project-like JSON attribute.
    """
    spec = source_for(table, column)
    if spec.form is Form.SEMANTIC_JSON:
        raise UnresolvedSourceError("semantic JSON requires a typed guarded source resolver")
    if column not in row:
        raise UnresolvedSourceError("source projection is missing its declared slot")
    value = row[column]
    if value is None:
        return ()
    keys: tuple[object, ...]
    if spec.form is Form.KEY_LIST:
        if not isinstance(value, list) or len(value) > 1024:
            raise UnresolvedSourceError("bounded storage-key list required")
        keys = tuple(value)
    else:
        keys = (value,)
    tenant = row.get("tenant_id")
    project = row.get("project_id")
    if not isinstance(tenant, uuid.UUID) or not tenant.int:
        raise UnresolvedSourceError("typed source tenant required")
    if project is None and spec.scope is SourceScope.TENANT_OR_PROJECT:
        expected_project = uuid.UUID(int=0)  # legacy tenant-master key sentinel, not a Project
    elif isinstance(project, uuid.UUID) and project.int:
        expected_project = project
    else:
        raise UnresolvedSourceError("typed source project required")
    result: list[str] = []
    for key in keys:
        if not isinstance(key, str) or len(key) > 1024:
            raise UnresolvedSourceError("bounded exact storage key required")
        try:
            key_tenant, digest = parse_key(key)
        except InvalidStorageKey:
            raise UnresolvedSourceError("invalid source storage key") from None
        if key_tenant != tenant or uuid.UUID(key.split("/")[1]) != expected_project:
            raise UnresolvedSourceError("source/key tenant or project mismatch")
        if spec.content_sha256_column:
            expected = row.get(spec.content_sha256_column)
            if (
                not isinstance(expected, str)
                or re.fullmatch(r"[a-f0-9]{64}", expected) is None
                or digest != expected
            ):
                raise UnresolvedSourceError("source content hash is missing or inconsistent")
        result.append(key)
    return tuple(result)


class Visibility(StrEnum):
    UNKNOWN = "UNKNOWN"
    TENANT = "TENANT"
    PROJECT = "PROJECT"
    USER_PRIVATE = "USER_PRIVATE"


@dataclass(frozen=True, slots=True)
class HandlingLabel:
    tenant_id: uuid.UUID
    visibility: Visibility
    project_id: uuid.UUID | None = None
    owner_user_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.visibility, Visibility):
            raise ValueError("explicit handling label required")
        for value in (self.tenant_id, self.project_id, self.owner_user_id):
            if value is not None and (not isinstance(value, uuid.UUID) or not value.int):
                raise ValueError("nonzero typed source identities required")
        if self.tenant_id is None or (
            self.visibility is Visibility.TENANT and self.project_id is not None
        ):
            raise ValueError("tenant source cannot name a project")
        if (
            self.visibility in (Visibility.PROJECT, Visibility.USER_PRIVATE)
            and self.project_id is None
        ):
            raise ValueError("project/private source requires project")
        if (self.visibility is Visibility.USER_PRIVATE) != (self.owner_user_id is not None):
            raise ValueError("private owner must be explicit, never inferred")


def required_handling(labels: tuple[HandlingLabel, ...]) -> HandlingLabel:
    """Most restrictive provenance label only; NEVER caller/recipient authorization."""
    if (
        not isinstance(labels, tuple)
        or not 1 <= len(labels) <= 256
        or any(not isinstance(label, HandlingLabel) for label in labels)
    ):
        raise UnresolvedSourceError("bounded explicit provenance labels required")
    if any(label.visibility is Visibility.UNKNOWN for label in labels):
        raise UnresolvedSourceError("unknown visibility cannot become project knowledge")
    tenants = {label.tenant_id for label in labels}
    projects = {label.project_id for label in labels if label.project_id is not None}
    owners = {label.owner_user_id for label in labels if label.owner_user_id is not None}
    if len(tenants) != 1 or len(projects) > 1 or len(owners) > 1:
        raise UnresolvedSourceError(
            "cross-scope/multi-owner lineage requires explicit reviewed sharing"
        )
    project = next(iter(projects), None)
    owner = next(iter(owners), None)
    visibility = (
        Visibility.USER_PRIVATE if owner else Visibility.PROJECT if project else Visibility.TENANT
    )
    return HandlingLabel(labels[0].tenant_id, visibility, project, owner)
