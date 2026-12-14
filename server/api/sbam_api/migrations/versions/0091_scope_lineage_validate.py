"""Validate the stage-1 NOT VALID lineage constraints (stage 2 of 2).

VALIDATE CONSTRAINT takes only SHARE UPDATE EXCLUSIVE, so writers continue while existing rows are
checked. A violation aborts with the constraint name only (no row data). The downgrade intentionally
leaves the constraints validated: PostgreSQL cannot un-validate, and the stricter state is safe;
0090's downgrade drops them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0091_scope_lineage_validate"
down_revision: str | Sequence[str] | None = "0090_scope_lineage_not_valid"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, constraint) frozen from 0090
CONSTRAINTS: tuple[tuple[str, str], ...] = tuple(
    [
        ("artifacts", "fk_artifacts_tenant_id_tenants"),
        ("assistant_threads", "fk_assistant_threads_tenant_id_tenants"),
        ("assistant_threads", "fk_assistant_threads_tenant_project"),
        ("assistant_threads", "fk_assistant_threads_user_scope"),
        ("certifications", "fk_certifications_tenant_id_tenants"),
        ("certifications", "fk_certifications_tenant_project"),
        ("code_attempts", "fk_code_attempts_manifest_scope"),
        ("code_attempts", "fk_code_attempts_sub_skill_scope"),
        ("code_attempts", "fk_code_attempts_tenant_id_tenants"),
        ("code_attempts", "fk_code_attempts_tenant_project"),
        ("code_attempts", "fk_code_attempts_workflow_scope"),
        ("customer_security_epochs", "fk_customer_security_epochs_tenant_id_tenants"),
        ("customer_session_admissions", "fk_customer_session_admissions_tenant_id_tenants"),
        ("customer_session_challenges", "fk_customer_session_challenges_tenant_id_tenants"),
        ("customer_session_leases", "fk_customer_session_leases_tenant_id_tenants"),
        ("customer_session_operations", "fk_customer_session_operations_tenant_id_tenants"),
        ("document_versions", "fk_document_versions_tenant_id_tenants"),
        ("document_versions", "fk_document_versions_tenant_project"),
        ("documents", "fk_documents_tenant_id_tenants"),
        ("email_outbox", "fk_email_outbox_tenant_id_tenants"),
        ("embedding_cache", "fk_embedding_cache_tenant_id_tenants"),
        ("gate_results", "fk_gate_results_code_attempt_scope"),
        ("gate_results", "fk_gate_results_sub_skill_scope"),
        ("gate_results", "fk_gate_results_tenant_id_tenants"),
        ("gate_results", "fk_gate_results_tenant_project"),
        ("gate_results", "fk_gate_results_workflow_scope"),
        ("invitations", "fk_invitations_tenant_id_tenants"),
        ("knowledge_sources", "fk_knowledge_sources_document_version_scope"),
        ("knowledge_sources", "fk_knowledge_sources_knowledge_version_scope"),
        ("knowledge_sources", "fk_knowledge_sources_tenant_id_tenants"),
        ("knowledge_sources", "fk_knowledge_sources_tenant_project"),
        ("knowledge_versions", "fk_knowledge_versions_master_snapshot_scope"),
        ("knowledge_versions", "fk_knowledge_versions_tenant_id_tenants"),
        ("knowledge_versions", "fk_knowledge_versions_tenant_project"),
        ("llm_budget_reservations", "fk_llm_budget_reservations_tenant_id_tenants"),
        ("llm_budget_reservations", "fk_llm_budget_reservations_tenant_project"),
        ("llm_calls", "fk_llm_calls_tenant_id_tenants"),
        ("llm_calls", "fk_llm_calls_tenant_project"),
        ("llm_derivatives", "fk_llm_derivatives_tenant_id_tenants"),
        ("llm_inflight", "fk_llm_inflight_tenant_id_tenants"),
        ("macro_skills", "fk_macro_skills_sow_version_scope"),
        ("macro_skills", "fk_macro_skills_tenant_id_tenants"),
        ("macro_skills", "fk_macro_skills_tenant_project"),
        ("macro_skills", "fk_macro_skills_workflow_scope"),
        ("master_documents", "fk_master_documents_master_entry_scope"),
        ("master_documents", "fk_master_documents_tenant_id_tenants"),
        ("master_documents", "fk_master_documents_tenant_project"),
        ("master_entries", "fk_master_entries_tenant_id_tenants"),
        ("master_entries", "fk_master_entries_tenant_project"),
        ("master_entry_versions", "fk_master_entry_versions_entry_scope"),
        ("master_entry_versions", "fk_master_entry_versions_tenant_id_tenants"),
        ("master_lists", "fk_master_lists_tenant_id_tenants"),
        ("master_snapshots", "fk_master_snapshots_tenant_id_tenants"),
        ("master_snapshots", "fk_master_snapshots_tenant_project"),
        ("notification_outbox", "fk_notification_outbox_tenant_id_tenants"),
        ("notifications", "fk_notifications_tenant_id_tenants"),
        ("notifications", "fk_notifications_tenant_project"),
        ("notifications", "fk_notifications_user_scope"),
        ("notifications", "fk_notifications_workflow_scope"),
        ("project_connections", "fk_project_connections_tenant_id_tenants"),
        ("project_connections", "fk_project_connections_tenant_project"),
        ("project_members", "fk_project_members_tenant_id_tenants"),
        ("project_token_caps", "fk_project_token_caps_tenant_id_tenants"),
        ("project_token_caps", "fk_project_token_caps_tenant_project"),
        ("registered_workflows", "fk_registered_workflows_certification_scope"),
        ("registered_workflows", "fk_registered_workflows_tenant_id_tenants"),
        ("registered_workflows", "fk_registered_workflows_tenant_project"),
        ("registered_workflows", "fk_registered_workflows_workflow_scope"),
        ("rule_settings", "fk_rule_settings_tenant_id_tenants"),
        ("rule_settings", "fk_rule_settings_tenant_project"),
        ("sandbox_runs", "fk_sandbox_runs_code_attempt_scope"),
        ("sandbox_runs", "fk_sandbox_runs_dataset_scope"),
        ("sandbox_runs", "fk_sandbox_runs_tenant_id_tenants"),
        ("sandbox_runs", "fk_sandbox_runs_tenant_project"),
        ("sow_exports", "fk_sow_exports_sow_version_scope"),
        ("sow_exports", "fk_sow_exports_tenant_id_tenants"),
        ("sow_exports", "fk_sow_exports_tenant_project"),
        ("sow_impacts", "fk_sow_impacts_base_version_scope"),
        ("sow_impacts", "fk_sow_impacts_sow_version_scope"),
        ("sow_impacts", "fk_sow_impacts_tenant_id_tenants"),
        ("sow_impacts", "fk_sow_impacts_tenant_project"),
        ("sow_impacts", "fk_sow_impacts_workflow_scope"),
        ("sow_versions", "fk_sow_versions_knowledge_version_scope"),
        ("sow_versions", "fk_sow_versions_llm_call_scope"),
        ("sow_versions", "fk_sow_versions_parent_version_scope"),
        ("sow_versions", "fk_sow_versions_sow_scope"),
        ("sow_versions", "fk_sow_versions_tenant_id_tenants"),
        ("sow_versions", "fk_sow_versions_tenant_project"),
        ("sows", "fk_sows_approved_version_scope"),
        ("sows", "fk_sows_current_version_scope"),
        ("sows", "fk_sows_tenant_id_tenants"),
        ("sows", "fk_sows_tenant_project"),
        ("sub_skill_edits", "fk_sub_skill_edits_sub_skill_scope"),
        ("sub_skill_edits", "fk_sub_skill_edits_tenant_id_tenants"),
        ("sub_skill_edits", "fk_sub_skill_edits_tenant_project"),
        ("sub_skill_edits", "fk_sub_skill_edits_workflow_scope"),
        ("sub_skill_manifests", "fk_sub_skill_manifests_sub_skill_scope"),
        ("sub_skill_manifests", "fk_sub_skill_manifests_tenant_id_tenants"),
        ("sub_skill_manifests", "fk_sub_skill_manifests_tenant_project"),
        ("sub_skills", "fk_sub_skills_macro_skill_scope"),
        ("sub_skills", "fk_sub_skills_reused_from_scope"),
        ("sub_skills", "fk_sub_skills_tenant_id_tenants"),
        ("sub_skills", "fk_sub_skills_tenant_project"),
        ("sub_skills", "fk_sub_skills_workflow_scope"),
        ("temporal_runs", "fk_temporal_runs_tenant_id_tenants"),
        ("temporal_runs", "fk_temporal_runs_tenant_project"),
        ("tenant_licenses", "fk_tenant_licenses_tenant_id_tenants"),
        ("tenant_srim_defaults", "fk_tenant_srim_defaults_tenant_id_tenants"),
        ("tenant_system_settings", "fk_tenant_system_settings_tenant_id_tenants"),
        ("test_cases", "fk_test_cases_dataset_scope"),
        ("test_cases", "fk_test_cases_tenant_id_tenants"),
        ("test_cases", "fk_test_cases_tenant_project"),
        ("test_datasets", "fk_test_datasets_sub_skill_scope"),
        ("test_datasets", "fk_test_datasets_tenant_id_tenants"),
        ("test_datasets", "fk_test_datasets_tenant_project"),
        ("test_runs", "fk_test_runs_code_attempt_scope"),
        ("test_runs", "fk_test_runs_sandbox_run_scope"),
        ("test_runs", "fk_test_runs_sub_skill_scope"),
        ("test_runs", "fk_test_runs_tenant_id_tenants"),
        ("test_runs", "fk_test_runs_tenant_project"),
        ("upload_reservations", "fk_upload_reservations_tenant_id_tenants"),
        ("upload_reservations", "fk_upload_reservations_tenant_project"),
        ("upload_reservations", "fk_upload_reservations_user_scope"),
        ("users", "fk_users_tenant_id_tenants"),
        ("workflow_manifests", "fk_workflow_manifests_tenant_id_tenants"),
        ("workflow_manifests", "fk_workflow_manifests_tenant_project"),
        ("workflow_manifests", "fk_workflow_manifests_workflow_scope"),
        ("workflow_schemas", "fk_workflow_schemas_source_document_scope"),
        ("workflow_schemas", "fk_workflow_schemas_tenant_id_tenants"),
        ("workflow_schemas", "fk_workflow_schemas_tenant_project"),
        ("workflow_schemas", "fk_workflow_schemas_workflow_scope"),
        ("workflow_versions", "fk_workflow_versions_sow_version_scope"),
        ("workflow_versions", "fk_workflow_versions_tenant_id_tenants"),
        ("workflow_versions", "fk_workflow_versions_tenant_project"),
        ("workflow_versions", "fk_workflow_versions_workflow_manifest_scope"),
        ("workflow_versions", "fk_workflow_versions_workflow_scope"),
        ("workflows", "fk_workflows_sow_version_scope"),
        ("workflows", "fk_workflows_tenant_id_tenants"),
        ("workflows", "fk_workflows_tenant_project"),
    ]
)


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("SET LOCAL lock_timeout='5s'"))
    bind.execute(sa.text("SET LOCAL statement_timeout='120s'"))
    for table, name in CONSTRAINTS:
        bind.execute(sa.text(f'ALTER TABLE sbam."{table}" VALIDATE CONSTRAINT "{name}"'))


def downgrade() -> None:
    """PostgreSQL cannot return a validated constraint to NOT VALID; keep it (stricter, safe)."""
