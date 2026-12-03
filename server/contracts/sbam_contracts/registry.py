"""Every exported root contract, in a fixed order (issue E1.2).

`python -m sbam_contracts.gen` writes one JSON Schema per entry (`schemas/<path>.schema.json`) and
one TypeScript file with every entry and the models they use (`client/src/contracts/index.ts`).
Adding a contract is one line here, then `make contracts`.
"""

from typing import Final

from pydantic import BaseModel

from sbam_contracts.account_approval import (
    AccountApprovalConfirm,
    AccountApprovalPending,
    AccountProvisioning,
    PrivilegedAccountIntent,
    ProvisionAccountInput,
)
from sbam_contracts.admin_licenses import LicenseRow, Licenses, LicensesView
from sbam_contracts.admin_settings import SettingRow, SystemSettings, SystemSettingsView
from sbam_contracts.api import ProblemDetail
from sbam_contracts.audit import AuditEntry
from sbam_contracts.budget import (
    BudgetCaps,
    BudgetState,
    ProjectTokenCaps,
    RaiseCap,
    TokenMeter,
)
from sbam_contracts.build_dashboard import BuildsResponse, GatesResponse
from sbam_contracts.build_timeline import BuildTimelineResponse
from sbam_contracts.code_view import (
    CodeAttemptList,
    CodeDiff,
    CodeFileView,
    WorkflowCodeTree,
    WorkflowFileView,
)
from sbam_contracts.connections import (
    Connection,
    ConnectionList,
    ConnectionTestResult,
    ConnectionUpdate,
    ConnectionValueIn,
    ConnectionValueResult,
    Readiness,
)
from sbam_contracts.documents import (
    CleanupResult,
    DocumentAccess,
    DocumentOut,
    OcrPage,
    ParsedDocument,
    ParseOutcome,
    ParseReport,
    PurgeRequest,
    PurgeResult,
    PurgeTarget,
    RelevanceAnswer,
    ScanOutcome,
    UploadRequest,
    UploadToken,
)
from sbam_contracts.evals import EvalSuite, EvalsView
from sbam_contracts.exports import ExportAccepted
from sbam_contracts.harness import TestRunTraces
from sbam_contracts.held_patch import HeldPatchResponse, PatchDecided, PatchDecision
from sbam_contracts.identity import (
    Me,
    Tenant,
    TenantUser,
    UserInvite,
    UserPatch,
)
from sbam_contracts.invitations import (
    Invitation,
    InvitationAccept,
    InvitationAccepted,
    InvitationCreate,
    InvitationList,
)
from sbam_contracts.isatvon14 import Agent, RuleViolation, SubSkill
from sbam_contracts.isatvon_grid import IsatvonSchemaResponse
from sbam_contracts.isatvon_macros import MacroExtraction, MacroSkillOut, SubSkillExtraction
from sbam_contracts.isatvon_workbench import (
    GenerateRequest,
    MacroSkillPatch,
    RegenerateInput,
    RegenerateRequest,
    SubSkillEditHistory,
    SubSkillPatch,
    ValidationReport,
    WorkbenchSubSkill,
    WorkbenchTree,
)
from sbam_contracts.knowledge import (
    KnowledgeDiff,
    KnowledgeGraphPage,
    KnowledgeNodeDetail,
    KnowledgeVersionList,
)
from sbam_contracts.llm_cache import LlmCacheInvalidate, LlmCacheInvalidated
from sbam_contracts.llm_slots import LlmSlotModel, LlmSlotsView
from sbam_contracts.llm_usage import LlmUsage, LlmUsageStage
from sbam_contracts.manifest import (
    Isa14Manifest,
    LoopSpec,
    SkillManifest,
    SrimDefaultsView,
    SrimRuntimeDefaults,
    WorkflowManifest,
)
from sbam_contracts.manifest_api import ManifestVersionList, ManifestView
from sbam_contracts.masters import (
    AgentsPayload,
    FiletypePayload,
    OrganizationPayload,
    RagReference,
    ReadmeTab,
    RulesPayload,
    SkillsPayload,
    ToolingPayload,
)
from sbam_contracts.masters_api import (
    FiletypeInfo,
    ImportReport,
    InclusionReport,
    MasterDocumentList,
    MasterDocumentOut,
    MasterDocumentPatch,
    MasterDocumentUpload,
    MasterEntry,
    MasterEntryCreate,
    MastersSnapshot,
    MasterTypes,
    MasterVersionCreate,
)
from sbam_contracts.masters_parse import MasterFileParseResult
from sbam_contracts.masters_scan import MastersImportAccepted, MastersScanStatus
from sbam_contracts.masters_v03 import (
    AgentsPayloadV03,
    MasterBulkReport,
    MasterBulkRequest,
    MasterList,
    MasterSamplesReport,
    OrganizationPayloadV03,
    RulesPayloadV03,
    SkillsPayloadV03,
    ToolingPayloadV03,
)
from sbam_contracts.mocks import MockDefinition, MockJournal, MockRunSetup
from sbam_contracts.notifications import Notification
from sbam_contracts.observability import ObservabilitySignal, ObservabilityView
from sbam_contracts.okf import (
    BundleCoverage,
    BundleManifest,
    OkfChunk,
    OkfEntity,
    OkfRelation,
)
from sbam_contracts.preflight import Preflight, PreflightCheck
from sbam_contracts.projects import (
    AssistantThread,
    AssistantThreadPut,
    PipelineTimeline,
    Project,
    ProjectCreate,
    ProjectGoalOut,
    ProjectGoalPut,
    ProjectMembers,
    ProjectMembersPut,
    ProjectPatch,
    WorkflowRename,
    WorkflowSummary,
)
from sbam_contracts.promptfoo import Suite, TestRunOut, TestRunsResponse
from sbam_contracts.repo_catalog import RepoCatalog, RepoScoutAnswer
from sbam_contracts.repo_choice import RepoAnswered, RepoAnswerRequest, RepoQuestion, RepoQuestions
from sbam_contracts.repo_decision import RepoDecision
from sbam_contracts.repo_overlay import RepoOverlay
from sbam_contracts.repo_scan import RepoScanReport
from sbam_contracts.request_change import (
    ChangeNoteAnswer,
    ChangeNoteList,
    RequestChangeAccepted,
    RequestChangeCreate,
)
from sbam_contracts.review import ReviewAnswer
from sbam_contracts.rules_workspace import (
    CostingTables,
    DuplicateDismissRequest,
    GuardrailLists,
    Guardrails,
    RbacMatrix,
    RuleCounts,
    RuleHistory,
    RuleHygiene,
    RuleMergeRequest,
    RuleRejectRequest,
    RuleReview,
    RuleSummary,
)
from sbam_contracts.runs import Run, RunAccepted
from sbam_contracts.runtime_registry import RuntimeRegistry
from sbam_contracts.sandbox import (
    EgressEvent,
    EgressPolicy,
    RunnerOutputs,
    RunnerRequest,
    SandboxLimits,
    SandboxRun,
)
from sbam_contracts.schema_sql import SchemaSqlSourcePut, WorkflowSchemaSql
from sbam_contracts.sow import SowDocument
from sbam_contracts.sow_api import (
    SowApproval,
    SowApproveRequest,
    SowCitationDetail,
    SowDiff,
    SowImpact,
    SowNewVersionRequest,
    SowOverview,
    SowRegenerateRequest,
    SowSaveRequest,
    SowVersionDetail,
    SowVersionList,
)
from sbam_contracts.staging import StagingStatus
from sbam_contracts.state_machines import StateMachineStates
from sbam_contracts.testgen import CasePost, CasePut, TestgenOutput, TestsResponse
from sbam_contracts.workflow_commit import (
    CommitAccepted,
    CommitStatus,
    StagingStartRequest,
    StagingStartResult,
)
from sbam_contracts.workflow_registry import RegisteredWorkflow
from sbam_contracts.workflow_repos import WorkflowRepositories
from sbam_contracts.workflow_versions import (
    CertificationTree,
    NewVersionRequest,
    NewVersionStarted,
    VersionDiff,
    WorkflowVersionDetail,
    WorkflowVersionList,
)

ROOTS: Final[tuple[tuple[str, type[BaseModel]], ...]] = (
    ("account_approval/intent", PrivilegedAccountIntent),
    ("account_approval/confirm", AccountApprovalConfirm),
    ("account_approval/pending", AccountApprovalPending),
    ("account_approval/provisioning", AccountProvisioning),
    ("account_approval/activity_input", ProvisionAccountInput),
    ("problem_detail", ProblemDetail),
    ("isatvon/agent", Agent),
    ("isatvon/sub_skill", SubSkill),
    ("isatvon/rule_violation", RuleViolation),
    ("isatvon/schema_response", IsatvonSchemaResponse),
    ("isatvon/workbench_tree", WorkbenchTree),
    ("isatvon/workbench_sub_skill", WorkbenchSubSkill),
    ("isatvon/sub_skill_patch", SubSkillPatch),
    ("isatvon/macro_skill_patch", MacroSkillPatch),
    ("isatvon/sub_skill_edit_history", SubSkillEditHistory),
    ("isatvon/regenerate_request", RegenerateRequest),
    ("isatvon/generate_request", GenerateRequest),
    ("isatvon/regenerate_input", RegenerateInput),
    ("isatvon/validation_report", ValidationReport),
    ("isatvon/macro_extraction", MacroExtraction),
    ("isatvon/macro_skill", MacroSkillOut),
    ("isatvon/sub_skill_extraction", SubSkillExtraction),
    ("build/builds_response", BuildsResponse),
    ("build/gates_response", GatesResponse),
    ("build/timeline_response", BuildTimelineResponse),
    ("build/review_answer", ReviewAnswer),
    ("held_patch/held_patch_response", HeldPatchResponse),
    ("held_patch/patch_decision", PatchDecision),
    ("held_patch/patch_decided", PatchDecided),
    ("request_change/create", RequestChangeCreate),
    ("request_change/accepted", RequestChangeAccepted),
    ("request_change/note_list", ChangeNoteList),
    ("request_change/answer", ChangeNoteAnswer),
    ("build/schema_sql", WorkflowSchemaSql),
    ("build/schema_sql_source_put", SchemaSqlSourcePut),
    ("manifest/isa14_manifest", Isa14Manifest),
    ("manifest/skill_manifest", SkillManifest),
    ("manifest/workflow_manifest", WorkflowManifest),
    ("manifest/loop_spec", LoopSpec),
    ("manifest/srim_runtime_defaults", SrimRuntimeDefaults),
    ("manifest/srim_defaults_view", SrimDefaultsView),
    ("observability/observability_signal", ObservabilitySignal),
    ("observability/observability_view", ObservabilityView),
    ("admin_licenses/license_row", LicenseRow),
    ("admin_licenses/licenses", Licenses),
    ("admin_licenses/licenses_view", LicensesView),
    ("evals/eval_suite", EvalSuite),
    ("evals/evals_view", EvalsView),
    ("llm_slots/llm_slot_model", LlmSlotModel),
    ("llm_slots/llm_slots_view", LlmSlotsView),
    ("admin_settings/setting_row", SettingRow),
    ("admin_settings/system_settings", SystemSettings),
    ("admin_settings/system_settings_view", SystemSettingsView),
    ("manifest/manifest_version_list", ManifestVersionList),
    ("manifest/manifest_view", ManifestView),
    ("masters/readme", ReadmeTab),
    ("masters/organization", OrganizationPayload),
    ("masters/rules", RulesPayload),
    ("masters/agents", AgentsPayload),
    ("masters/skills", SkillsPayload),
    ("masters/tooling", ToolingPayload),
    ("masters/filetype", FiletypePayload),
    ("masters/rag_reference", RagReference),
    ("sow/sow_document", SowDocument),
    ("sow/overview", SowOverview),
    ("sow/version_list", SowVersionList),
    ("sow/version_detail", SowVersionDetail),
    ("sow/save_request", SowSaveRequest),
    ("sow/diff", SowDiff),
    ("sow/regenerate_request", SowRegenerateRequest),
    ("sow/approve_request", SowApproveRequest),
    ("sow/approval", SowApproval),
    ("sow/citation_detail", SowCitationDetail),
    ("code/attempt_list", CodeAttemptList),
    ("code/file_view", CodeFileView),
    ("code/diff", CodeDiff),
    ("code/workflow_tree", WorkflowCodeTree),
    ("code/workflow_file", WorkflowFileView),
    ("sow/new_version_request", SowNewVersionRequest),
    ("sow/impact", SowImpact),
    ("runs/run", Run),
    ("runs/run_accepted", RunAccepted),
    ("runtime_registry/runtime_registry", RuntimeRegistry),
    ("state_machines/states", StateMachineStates),
    ("identity/tenant", Tenant),
    ("identity/me", Me),
    ("identity/user_invite", UserInvite),
    ("identity/user_patch", UserPatch),
    ("identity/tenant_user", TenantUser),
    ("invitations/invitation", Invitation),
    ("invitations/invitation_create", InvitationCreate),
    ("invitations/invitation_accept", InvitationAccept),
    ("invitations/invitation_list", InvitationList),
    ("invitations/invitation_accepted", InvitationAccepted),
    ("projects/project", Project),
    ("projects/project_create", ProjectCreate),
    ("projects/project_patch", ProjectPatch),
    ("projects/project_goal_put", ProjectGoalPut),
    ("projects/project_goal", ProjectGoalOut),
    ("projects/assistant_thread_put", AssistantThreadPut),
    ("projects/assistant_thread", AssistantThread),
    ("projects/project_members_put", ProjectMembersPut),
    ("projects/project_members", ProjectMembers),
    ("projects/pipeline_timeline", PipelineTimeline),
    ("projects/workflow_summary", WorkflowSummary),
    ("projects/workflow_rename", WorkflowRename),
    ("documents/upload_request", UploadRequest),
    ("documents/upload_token", UploadToken),
    ("documents/scan_outcome", ScanOutcome),
    ("documents/parsed_document", ParsedDocument),
    ("documents/parse_report", ParseReport),
    ("documents/parse_outcome", ParseOutcome),
    ("documents/ocr_page", OcrPage),
    ("documents/relevance_answer", RelevanceAnswer),
    ("masters/master_entry_create", MasterEntryCreate),
    ("masters/master_version_create", MasterVersionCreate),
    ("masters/master_entry", MasterEntry),
    ("masters/filetype_info", FiletypeInfo),
    ("masters/masters_snapshot", MastersSnapshot),
    ("masters/inclusion_report", InclusionReport),
    ("masters/import_report", ImportReport),
    ("masters/master_types", MasterTypes),
    ("masters/master_document_upload", MasterDocumentUpload),
    ("masters/master_document_patch", MasterDocumentPatch),
    ("masters/master_document", MasterDocumentOut),
    ("masters/master_document_list", MasterDocumentList),
    ("masters_parse/result", MasterFileParseResult),
    ("masters_scan/accepted", MastersImportAccepted),
    ("masters_scan/status", MastersScanStatus),
    ("masters_v03/organization", OrganizationPayloadV03),
    ("masters_v03/rules", RulesPayloadV03),
    ("masters_v03/agents", AgentsPayloadV03),
    ("masters_v03/skills", SkillsPayloadV03),
    ("masters_v03/tooling", ToolingPayloadV03),
    ("masters_v03/master_list", MasterList),
    ("masters_v03/bulk_request", MasterBulkRequest),
    ("masters_v03/bulk_report", MasterBulkReport),
    ("masters_v03/samples_report", MasterSamplesReport),
    ("rules_workspace/rule_reject_request", RuleRejectRequest),
    ("rules_workspace/rule_merge_request", RuleMergeRequest),
    ("rules_workspace/duplicate_dismiss_request", DuplicateDismissRequest),
    ("rules_workspace/rule_summary", RuleSummary),
    ("rules_workspace/rule_history", RuleHistory),
    ("rules_workspace/rule_review", RuleReview),
    ("rules_workspace/rule_hygiene", RuleHygiene),
    ("rules_workspace/rule_counts", RuleCounts),
    ("rules_workspace/rbac_matrix", RbacMatrix),
    ("rules_workspace/guardrails", Guardrails),
    ("rules_workspace/guardrail_lists", GuardrailLists),
    ("rules_workspace/costing_tables", CostingTables),
    ("documents/document", DocumentOut),
    ("documents/document_access", DocumentAccess),
    ("documents/purge_target", PurgeTarget),
    ("documents/purge_request", PurgeRequest),
    ("documents/purge_result", PurgeResult),
    ("documents/cleanup_result", CleanupResult),
    ("notifications/notification", Notification),
    ("audit/audit_entry", AuditEntry),
    ("okf/bundle", BundleManifest),
    ("okf/entity", OkfEntity),
    ("okf/relation", OkfRelation),
    ("okf/chunk", OkfChunk),
    ("okf/coverage", BundleCoverage),
    ("knowledge/version_list", KnowledgeVersionList),
    ("knowledge/graph_page", KnowledgeGraphPage),
    ("knowledge/node_detail", KnowledgeNodeDetail),
    ("knowledge/diff", KnowledgeDiff),
    ("mocks/mock_definition", MockDefinition),
    ("mocks/mock_run_setup", MockRunSetup),
    ("mocks/mock_journal", MockJournal),
    ("testgen/testgen_output", TestgenOutput),
    ("testgen/tests_response", TestsResponse),
    ("testgen/case_put", CasePut),
    ("testgen/case_post", CasePost),
    ("promptfoo/suite", Suite),
    ("promptfoo/test_run", TestRunOut),
    ("promptfoo/test_runs_response", TestRunsResponse),
    ("promptfoo/test_run_traces", TestRunTraces),
    ("llm_cache/invalidate", LlmCacheInvalidate),
    ("llm_cache/invalidated", LlmCacheInvalidated),
    ("llm_usage/usage", LlmUsage),
    ("llm_usage/stage", LlmUsageStage),
    ("preflight/preflight", Preflight),
    ("preflight/check", PreflightCheck),
    ("sandbox/limits", SandboxLimits),
    ("sandbox/egress_policy", EgressPolicy),
    ("sandbox/egress_event", EgressEvent),
    ("sandbox/run", SandboxRun),
    ("sandbox/runner_request", RunnerRequest),
    ("sandbox/runner_outputs", RunnerOutputs),
    ("repo/decision", RepoDecision),
    ("repo/catalog", RepoCatalog),
    ("repo/overlay", RepoOverlay),
    ("repo/scan", RepoScanReport),
    ("repo/scout_answer", RepoScoutAnswer),
    ("repo_choice/question", RepoQuestion),
    ("repo_choice/answer_request", RepoAnswerRequest),
    ("repo_choice/answered", RepoAnswered),
    ("repo_choice/questions", RepoQuestions),
    ("workflow_registry/registration", RegisteredWorkflow),
    ("staging/status", StagingStatus),
    ("workflow_commit/status", CommitStatus),
    ("workflow_commit/accepted", CommitAccepted),
    ("workflow_commit/staging_start_request", StagingStartRequest),
    ("workflow_commit/staging_start_result", StagingStartResult),
    ("workflow/repositories", WorkflowRepositories),
    ("workflow_versions/list", WorkflowVersionList),
    ("workflow_versions/new_request", NewVersionRequest),
    ("workflow_versions/new_started", NewVersionStarted),
    ("workflow_versions/certification_tree", CertificationTree),
    ("workflow_versions/detail", WorkflowVersionDetail),
    ("workflow_versions/diff", VersionDiff),
    ("exports/accepted", ExportAccepted),
    ("budget/caps", BudgetCaps),
    ("budget/state", BudgetState),
    ("budget/project_caps", ProjectTokenCaps),
    ("budget/meter", TokenMeter),
    ("budget/raise", RaiseCap),
    ("connections/connection", Connection),
    ("connections/connection_list", ConnectionList),
    ("connections/value_in", ConnectionValueIn),
    ("connections/value_result", ConnectionValueResult),
    ("connections/update", ConnectionUpdate),
    ("connections/test_result", ConnectionTestResult),
    ("connections/readiness", Readiness),
)
