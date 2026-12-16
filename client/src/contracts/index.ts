// GENERATED — DO NOT EDIT. Source: server/contracts (Pydantic).
// Regenerate with `make contracts`; CI fails if this file differs from a fresh generation.
// source-sha256:c191fd575b8a88953ffb28b9b2ba987c91c66af9c264931cc665b8fd8cbad28f

/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProvisioningState".
 */
export type ProvisioningState = "AWAITING_ACCEPTANCE" | "PENDING" | "PREPARED" | "ACTIVE" | "COMPLETE" | "FAILED";
/**
 * Stable machine-readable error codes. Add new codes here; never rename or reuse one.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ErrorCode".
 */
export type ErrorCode =
  | "VALIDATION_ERROR"
  | "UNAUTHENTICATED"
  | "FORBIDDEN"
  | "WRONG_PORTAL"
  | "NOT_FOUND"
  | "METHOD_NOT_ALLOWED"
  | "CONFLICT"
  | "PRECONDITION_FAILED"
  | "PRECONDITION_REQUIRED"
  | "PAYLOAD_TOO_LARGE"
  | "UNSUPPORTED_MEDIA_TYPE"
  | "RESOURCE_LOCKED"
  | "RATE_LIMITED"
  | "SERVICE_UNAVAILABLE"
  | "FEATURE_UNAVAILABLE"
  | "INTERNAL_ERROR"
  | "IDEMPOTENCY_KEY_REUSED"
  | "INVALID_CURSOR"
  | "VERSION_CONFLICT"
  | "INVALID_TRANSITION"
  | "READ_ONLY"
  | "GONE"
  | "TENANT_MISMATCH"
  | "TENANT_SUSPENDED"
  | "IDP_UNAVAILABLE"
  | "LAST_ADMIN"
  | "USER_EXISTS"
  | "EMAIL_DOMAIN_NOT_ALLOWED"
  | "DUPLICATE_NAME"
  | "PROJECT_ARCHIVED"
  | "DRAFT_EXISTS"
  | "STRUCTURE_MISMATCH"
  | "FILETYPE_FROZEN"
  | "SNAPSHOT_PROJECT_MISMATCH"
  | "SECRET_VALUE_NOT_ALLOWED"
  | "FILE_TOO_LARGE"
  | "FILE_LIMIT_REACHED"
  | "UNSUPPORTED_TYPE"
  | "INVALID_ENCODING"
  | "NESTED_ARCHIVE"
  | "ARCHIVE_LIMIT"
  | "PATH_UNSAFE"
  | "HASH_MISMATCH"
  | "NO_DOCUMENTS"
  | "PARSE_ERROR"
  | "DOCUMENT_NOT_RELEASED"
  | "CORRUPT"
  | "ENCRYPTED"
  | "EMPTY"
  | "TIMEOUT"
  | "SCAN_UNAVAILABLE"
  | "OCR_UNAVAILABLE"
  | "MALWARE"
  | "KNOWLEDGE_BUILDING"
  | "KNOWLEDGE_NOT_READY"
  | "COGNEE_ACL_DISABLED"
  | "SOW_STALE"
  | "SOW_LOCKED"
  | "SOW_APPROVED"
  | "SOW_NOT_APPROVED"
  | "SOW_NOT_LATEST"
  | "SOW_VERSION_CONFLICT"
  | "SOW_GENERATING"
  | "EXPORT_TIMEOUT"
  | "CLARIFY_TIMEOUT"
  | "NO_APPROVED_SOW"
  | "NOT_IN_REVIEW"
  | "PIPELINE_RUNNING"
  | "PIPELINE_NOT_WAITING"
  | "TEMPORAL_UNAVAILABLE"
  | "ORCHESTRATOR_UNAVAILABLE"
  | "ISATVON_CONTRACT"
  | "SKILL_ID_PREFIX_MISMATCH"
  | "MACRO_REQUIRES_SUB_SKILL"
  | "GATE_PARSE_ERROR"
  | "UNRESOLVED_IDENTIFIER"
  | "TYPE_MISMATCH"
  | "SCHEMA_PARSE_ERROR"
  | "LIBRARY_NOT_IN_REGISTRY"
  | "TOOLS_NOT_DECOUPLED"
  | "WORKFLOW_BUILDING"
  | "DAG_CYCLE"
  | "SCHEMA_SQL_MISSING"
  | "MIN_TEST_CASES"
  | "MOCK_UNMATCHED"
  | "WORKFLOW_FROZEN"
  | "NOT_FROZEN";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DiffKind".
 */
export type DiffKind = "renamed" | "added" | "removed" | "reordered";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ExternalKind".
 */
export type ExternalKind = "FILE" | "API" | "URL";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "JsonValue".
 */
export type JsonValue = string | number | boolean | null | JsonValue[] | {[key: string]: JsonValue};
/**
 * The only cell editors the client implements (allow-list).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Editor".
 */
export type Editor =
  "text" | "largeText" | "number" | "boolean" | "json" | "expression" | "stringList" | "select" | "readonly";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowState".
 */
export type WorkflowState =
  | "CREATED"
  | "ISATVON_EXTRACTING"
  | "ISATVON_REVIEW"
  | "BUILDING"
  | "CERTIFYING"
  | "CERTIFIED"
  | "FROZEN"
  | "EXTRACTION_FAILED"
  | "NEEDS_FDE_REVIEW"
  | "WORKFLOW_VALIDATION_FAILED"
  | "CANCELLED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SubSkillState".
 */
export type SubSkillState =
  | "DRAFT"
  | "VALID"
  | "INVALID"
  | "BUILDING"
  | "CORRECTING"
  | "TESTING"
  | "TESTING_BLOCKED"
  | "NEEDS_FDE_REVIEW"
  | "DEPENDENCY_FAILED"
  | "BUILD_ERROR"
  | "CERTIFIED"
  | "FROZEN"
  | "INVALIDATED"
  | "SUPERSEDED";
/**
 * Agent = TD Macro Skill (§14.5).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AgentState".
 */
export type AgentState = "PENDING" | "BUILDING" | "CERTIFIED" | "FROZEN";
/**
 * Where a build is, for the `build_status` query (the activities' names, TD §13.2).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BuildStage".
 */
export type BuildStage =
  | "queued"
  | "choose_repo"
  | "build_manifest"
  | "check_libraries"
  | "render_skeleton"
  | "generate_bodies"
  | "assemble"
  | "ast_gate"
  | "static_gate"
  | "import_gate"
  | "compliance_gates"
  | "review_code"
  | "generate_tests"
  | "build_promptfoo_suite"
  | "run_sandbox_tests"
  | "certify_sub_skill"
  | "correct"
  | "wait_retry"
  | "wait_repo_choice"
  | "done";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GateStatus".
 */
export type GateStatus = "PENDING" | "RUNNING" | "PASSED" | "FAILED" | "SKIPPED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TestRunState".
 */
export type TestRunState = "PASS" | "FAIL" | "NON_CERTIFYING" | "BLOCKED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WaitingKind".
 */
export type WaitingKind = "REPO_QUESTION";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoQuestionKind".
 */
export type RepoQuestionKind = "CLOSE_CANDIDATES" | "WEAK_MATCH" | "NO_CANDIDATE";
/**
 * The dashboard's gate columns, in display order (TD §7 `gate_results.gate` plus the two the
 * dashboard adds: CODEGEN for generation itself and LOOP_TESTS for the sandbox loop tests).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GateName".
 */
export type GateName =
  | "ISATVON_CONTRACT"
  | "LIBRARIES"
  | "SCHEMA_SQL"
  | "CODEGEN"
  | "AST_SYNTAX"
  | "AST_SKELETON"
  | "AST_CONFORMANCE"
  | "AST_DECOUPLING"
  | "AST_NO_MANUAL_LOOP"
  | "AST_HANDOFF"
  | "AST_IMPORTS"
  | "AST_SQL_SAFETY"
  | "RUFF"
  | "BLACK"
  | "MYPY"
  | "CLAMAV"
  | "BANDIT"
  | "IMPORT_RESOLUTION"
  | "REPO_LICENCE"
  | "DEPENDENCY_VULN"
  | "MCP_COMPLIANCE"
  | "UI_BUNDLE"
  | "REVIEW"
  | "LOOP_TESTS";
/**
 * How serious a static-gate finding is (E12.4). A gate fails on a HIGH finding; LOW and MEDIUM
 * ones are reported (Bandit's own scale; Ruff, Black, MyPy and ClamAV findings are all HIGH).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "sbam_contracts__build_dashboard__Severity".
 */
export type SbamContracts_BuildDashboard__Severity = "LOW" | "MEDIUM" | "HIGH";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StepKind".
 */
export type StepKind = "TRANSITION" | "MODEL" | "CODE_ATTEMPT" | "GATE";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StepStatus".
 */
export type StepStatus = "OK" | "FAILED" | "RUNNING";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ReviewVerdict".
 */
export type ReviewVerdict = "PASS" | "FAIL";
/**
 * What kind of deviation a finding is; the finding code is `REVIEW_<category>`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ReviewCategory".
 */
export type ReviewCategory =
  "SPEC_MISMATCH" | "MISSING_REQUIREMENT" | "WRONG_OUTPUT" | "HANDOFF" | "STATE_WRITE" | "SAFETY" | "OTHER";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ReviewType".
 */
export type ReviewType = "INITIAL" | "REPAIR_RECHECK" | "SCHEMA_GAP_ASSESSMENT";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ReviewStatus".
 */
export type ReviewStatus = "APPROVED" | "NEEDS_REPAIR" | "BLOCKED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ArtifactType".
 */
export type ArtifactType = "SOW" | "ISATVON" | "CUSTOMER_DOCUMENT" | "MASTERS" | "GOAL" | "SMOKE_TEST";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RequirementResult".
 */
export type RequirementResult =
  "COVERED" | "PARTIALLY_COVERED" | "NOT_COVERED" | "INCORRECTLY_MAPPED" | "AMBIGUOUS" | "NOT_APPLICABLE";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FindingCategory".
 */
export type FindingCategory =
  | "MISSING_FIELD"
  | "INCORRECT_TYPE"
  | "WRONG_TABLE"
  | "MISSING_TABLE"
  | "MISSING_RELATIONSHIP"
  | "INCORRECT_CONSTRAINT"
  | "DUPLICATE_DATA"
  | "REQUIREMENT_CONFLICT"
  | "OTHER";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ReviewSeverity".
 */
export type ReviewSeverity = "CRITICAL" | "HIGH" | "MEDIUM" | "LOW";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProposedAction".
 */
export type ProposedAction =
  "ADD_FIELD" | "MODIFY_FIELD" | "MOVE_FIELD" | "ADD_TABLE" | "ADD_RELATIONSHIP" | "MODIFY_CONSTRAINT" | "OTHER";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RecommendationAction".
 */
export type RecommendationAction = "APPROVE" | "REPAIR" | "ESCALATE";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GapVerdict".
 */
export type GapVerdict =
  "GENUINE_GAP" | "ALREADY_REPRESENTED" | "AGENT_MISUNDERSTANDING" | "UNSUPPORTED_BY_REQUIREMENTS" | "AMBIGUOUS";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RequirementPersistence".
 */
export type RequirementPersistence = "PERSISTENT" | "TRANSIENT_ONLY";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EvidenceDisposition".
 */
export type EvidenceDisposition = "REQUIREMENTS" | "NO_DATA_REQUIREMENT";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ChangeNoteStatus".
 */
export type ChangeNoteStatus = "PROCESSING" | "REBUILDING" | "HELD_PATCH" | "PARKED" | "QUEUED";
/**
 * What a run works on; `subject_id` is that entity's id.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SubjectType".
 */
export type SubjectType = "project" | "document_version" | "sub_skill";
/**
 * Execution state as mirrored in `temporal_runs` (Temporal's workflow execution status).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RunState".
 */
export type RunState = "RUNNING" | "COMPLETED" | "FAILED" | "CANCELLED" | "TERMINATED" | "TIMED_OUT";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ChangeNoteOutcome".
 */
export type ChangeNoteOutcome = "CODE" | "MEANING";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SchemaSource".
 */
export type SchemaSource = "UPLOADED" | "GENERATED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ManifestStatus".
 */
export type ManifestStatus = "DRAFT" | "VALIDATING" | "APPROVED" | "SUPERSEDED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CertificationState".
 */
export type CertificationState = "CERTIFIED" | "FROZEN";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EmailPolicyMode".
 */
export type EmailPolicyMode = "any" | "allowlist";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DomainKind".
 */
export type DomainKind = "public" | "company";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowVersionStatus".
 */
export type SowVersionStatus = "GENERATED" | "IN_REVIEW" | "APPROVED" | "SUPERSEDED" | "GENERATION_FAILED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowVersionSource".
 */
export type SowVersionSource = "GENERATED" | "EDITED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SectionChange".
 */
export type SectionChange = "ADDED" | "REMOVED" | "MODIFIED" | "UNCHANGED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GroupKind".
 */
export type GroupKind = "sub_skill" | "workflow";
/**
 * Where a file of the Workflow's code comes from (ADR 0028, WG-15).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FileTag".
 */
export type FileTag = "reused" | "customized" | "generated";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Actor".
 */
export type Actor = "FDE" | "ADMIN" | "SYSTEM";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MachineName".
 */
export type MachineName =
  "project_pipeline" | "workflow" | "document_version" | "sow_version" | "sub_skill" | "agent" | "knowledge_version";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProjectPipelineState".
 */
export type ProjectPipelineState =
  | "IDLE"
  | "INGESTING"
  | "KNOWLEDGE_BUILDING"
  | "SOW_GENERATING"
  | "SOW_REVIEW"
  | "SOW_APPROVED"
  | "WORKFLOW_CREATED"
  | "INGESTION_FAILED"
  | "KNOWLEDGE_FAILED"
  | "SOW_GENERATION_FAILED"
  | "CANCELLED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DocumentVersionState".
 */
export type DocumentVersionState =
  "UPLOADED" | "SCANNING" | "REJECTED" | "SCAN_FAILED" | "PARSING" | "PARSED" | "PARSE_FAILED" | "DELETED" | "PURGED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowVersionState".
 */
export type SowVersionState = "GENERATED" | "IN_REVIEW" | "APPROVED" | "SUPERSEDED" | "GENERATION_FAILED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "KnowledgeVersionState".
 */
export type KnowledgeVersionState = "BUILDING" | "READY" | "FAILED" | "OUTDATED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TenantStatus".
 */
export type TenantStatus = "ACTIVE" | "SUSPENDED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "UserStatus".
 */
export type UserStatus = "INVITED" | "ACTIVE" | "DEACTIVATED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "InvitationState".
 */
export type InvitationState = "PENDING" | "ACCEPTED" | "EXPIRED" | "REVOKED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProjectStatus".
 */
export type ProjectStatus = "ACTIVE" | "ARCHIVED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "IsatvonKey".
 */
export type IsatvonKey = "I" | "S" | "A" | "T" | "V" | "O" | "N";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AssistantRole".
 */
export type AssistantRole = "user" | "assistant";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PipelineStepStatus".
 */
export type PipelineStepStatus = "pending" | "running" | "done" | "failed" | "cancelled";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ScanStatus".
 */
export type ScanStatus = "CLEAN" | "INFECTED" | "SCAN_FAILED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BlockType".
 */
export type BlockType = "heading" | "paragraph" | "list_item" | "row" | "cell" | "table";
/**
 * What became of one attachment of an e-mail (E4.6).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AttachmentOutcome".
 */
export type AttachmentOutcome = "REGISTERED" | "FILE_LIMIT_REACHED" | "TOO_LARGE" | "TOO_DEEP";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RelevanceLevel".
 */
export type RelevanceLevel = "HIGH" | "MEDIUM" | "LOW";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterType".
 */
export type MasterType = "ORGANIZATION" | "RULES" | "AGENTS" | "SKILLS" | "TOOLING" | "FILETYPE";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterStatus".
 */
export type MasterStatus = "PROPOSED" | "ILLUSTRATIVE" | "APPROVED" | "RETIRED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SourceKind".
 */
export type SourceKind = "BAM_0_2_SAMPLE" | "TEMPLATE_ROW" | "ADMIN_ENTRY";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ImportMode".
 */
export type ImportMode = "validate-only" | "upsert";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RouteSource".
 */
export type RouteSource = "DEFAULT_BY_FILETYPE" | "ADMIN_OVERRIDE" | "CLASSIFIER";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ParseStatus".
 */
export type ParseStatus = "PENDING" | "PARSING" | "PARSED" | "FAILED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MastersScanKind".
 */
export type MastersScanKind = "IMPORT" | "DOCUMENT";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MastersScanState".
 */
export type MastersScanState = "QUEUED" | "RUNNING" | "DONE" | "FAILED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ConditionJoin".
 */
export type ConditionJoin = "IF" | "AND" | "OR";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ConditionOp".
 */
export type ConditionOp = "<" | "<=" | "=" | ">=" | ">" | "!=" | "contains";
/**
 * The five rule families of the Rules master (BuLLM Rules Master SOP, #1350).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RuleFamily".
 */
export type RuleFamily = "Business" | "Policy and access" | "Validation" | "Optimization" | "Runtime";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AgentKind".
 */
export type AgentKind = "Agent" | "Assistant";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RuleLifecycle".
 */
export type RuleLifecycle = "Draft" | "Active" | "Retired";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ReviewState".
 */
export type ReviewState = "none" | "ok" | "due_soon" | "overdue";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RbacCell".
 */
export type RbacCell = "yes" | "limited" | "no";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GuardrailType".
 */
export type GuardrailType = "Mask Specific Words" | "Abusive Words";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GuardrailAction".
 */
export type GuardrailAction = "Block Prompt" | "Redact" | "Warn User" | "Send Notification";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "NotificationType".
 */
export type NotificationType =
  | "SOW_READY"
  | "BREAKDOWN_READY"
  | "SUBSKILL_NEEDS_REVIEW"
  | "WORKFLOW_CERTIFIED"
  | "WORKFLOW_FROZEN"
  | "EXPORT_READY"
  | "DOCUMENT_REJECTED"
  | "GENERATION_FAILED"
  | "STAGE_COMPLETED"
  | "REMINDER"
  | "TOKEN_BUDGET_WARNING"
  | "TOKEN_BUDGET_LIMIT";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CoverageStatus".
 */
export type CoverageStatus = "COVERED" | "CHUNKS_ONLY" | "FAILED";
/**
 * A document's fate in one knowledge build (E5.2); the OKF bundle (E5.3) refines ADDED.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SourceStatus".
 */
export type SourceStatus = "ADDED" | "FAILED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ExpectedTerminal".
 */
export type ExpectedTerminal = "SUCCESS" | "ESCALATED" | "NO_OP";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CaseKind".
 */
export type CaseKind = "PASS_FIRST" | "PASS_AFTER_RETRY" | "ESCALATION" | "NO_OP" | "EDGE" | "FDE";
/**
 * What a suite assertion checks. The values are the `Assertion.type` a test case may carry.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AssertionType".
 */
export type AssertionType =
  | "output_schema"
  | "state_handoff_id"
  | "terminal_state"
  | "expected_output"
  | "iterations_within_bound"
  | "cycle_time_within_budget"
  | "handoff_rows"
  | "ui_updates"
  | "llm_rubric";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CheckStatus".
 */
export type CheckStatus = "ok" | "mock" | "degraded" | "down";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EgressVerdict".
 */
export type EgressVerdict = "ALLOW" | "BLOCK" | "UNKNOWN";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EgressSource".
 */
export type EgressSource = "L7_PROXY" | "GUEST_PROBE" | "HOST_TAP";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SandboxMode".
 */
export type SandboxMode = "CUBESANDBOX" | "LOCAL_DOCKER_NONCERT";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SandboxRunStatus".
 */
export type SandboxRunStatus = "STARTED" | "FINISHED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FailureCategory".
 */
export type FailureCategory =
  | "IMPORT_ERROR"
  | "RUNTIME_ERROR"
  | "TIMEOUT"
  | "OOM"
  | "OUTPUT_SCHEMA_MISMATCH"
  | "ASSERTION_FAILED"
  | "EGRESS_BLOCKED"
  | "INFRA_ERROR";
/**
 * Why a run is INFRA_ERROR; stored in the run row so an operator sees the cause.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "InfraReason".
 */
export type InfraReason =
  | "NOT_CONFIGURED"
  | "HOST_UNREACHABLE"
  | "HASH_MISMATCH"
  | "INPUT_MISMATCH"
  | "TEMPLATE_DIGEST_MISMATCH"
  | "VM_CREATE_FAILED"
  | "VM_BOOT_TIMEOUT"
  | "RUNNER_FAILED"
  | "DATASET_INVALID"
  | "EGRESS_LOG_UNAVAILABLE"
  | "DESTROY_FAILED"
  | "CANCELLED"
  | "SUPERSEDED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoOutcome".
 */
export type RepoOutcome = "REPO" | "GENERATED";
/**
 * Where a candidate came from: the priority order of ADR 0028, in the order it is tried.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoSource".
 */
export type RepoSource = "ISATVON" | "ADMIN_AGENTS" | "ADMIN_TOOLING" | "FDE";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DecidedBy".
 */
export type DecidedBy = "AUTO" | "FDE";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RejectReason".
 */
export type RejectReason = "NOT_HTTPS" | "HAS_CREDENTIALS" | "HAS_QUERY" | "PRIVATE_ADDRESS" | "INVALID_URL";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FetchDecision".
 */
export type FetchDecision = "VENDORED" | "REFUSED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RefusalReason".
 */
export type RefusalReason = "HOST_NOT_APPROVED" | "CLONE_FAILED" | "LICENCE" | "MALWARE" | "UNSAFE_TREE" | "TOO_LARGE";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LicenceVerdict".
 */
export type LicenceVerdict = "ALLOWED" | "REFUSED" | "UNKNOWN";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "sbam_contracts__repo_scan__Severity".
 */
export type SbamContracts_RepoScan__Severity = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL" | "UNKNOWN";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoAnswerAction".
 */
export type RepoAnswerAction = "CHOOSE" | "NO_REPO";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RegistryKind".
 */
export type RegistryKind = "staging" | "production";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RegistryStatus".
 */
export type RegistryStatus = "REGISTERED" | "SUPERSEDED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StagingState".
 */
export type StagingState = "NOT_DEPLOYED" | "PENDING_RUNTIME" | "RUNNING" | "FAILED" | "STOPPED" | "SUPERSEDED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StagingHealth".
 */
export type StagingHealth = "HEALTHY" | "UNREACHABLE" | "UNKNOWN";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CommitCheckName".
 */
export type CommitCheckName = "WORKFLOW_CERTIFIED" | "SUB_SKILLS_CERTIFIED" | "MCP_SERVER" | "UI_BUNDLE" | "SECRETS";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BlockerReason".
 */
export type BlockerReason = "MISSING" | "NOT_TESTED" | "TEST_FAILED" | "INVALID_NAME";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CommitState".
 */
export type CommitState = "NOT_COMMITTED" | "COMMITTING" | "COMMITTED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StagingStartStatus".
 */
export type StagingStartStatus = "STARTED" | "PENDING_RUNTIME" | "FAILED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SbomKind".
 */
export type SbomKind = "repository" | "dependency";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BudgetScope".
 */
export type BudgetScope = "SUB_SKILL" | "WORKFLOW" | "KNOWLEDGE";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BudgetLevel".
 */
export type BudgetLevel = "OK" | "FIRST_ALERT" | "SECOND_ALERT" | "STOPPED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ConnectionSource".
 */
export type ConnectionSource = "ISATVON" | "REPO" | "FDE";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ConnectionStatus".
 */
export type ConnectionStatus = "MISSING" | "SET" | "TESTED" | "TEST_FAILED";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ConnectionTestMode".
 */
export type ConnectionTestMode = "HTTP" | "NONE";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProbeMethod".
 */
export type ProbeMethod = "GET" | "HEAD";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AuthScheme".
 */
export type AuthScheme = "BEARER" | "BASIC" | "HEADER" | "QUERY";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ConnectionTestOutcome".
 */
export type ConnectionTestOutcome =
  | "OK"
  | "UNAUTHORIZED"
  | "NOT_FOUND"
  | "RATE_LIMITED"
  | "SERVER_ERROR"
  | "REDIRECT"
  | "UNREACHABLE"
  | "TIMEOUT"
  | "TLS_ERROR"
  | "BLOCKED_HOST";
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CleanStep".
 */
export type CleanStep = "TRIMMED" | "UNQUOTED";

/**
 * Every SBAM contract root model (sbam_contracts/registry.py).
 */
export interface SbamContracts {
  PrivilegedAccountIntent?: PrivilegedAccountIntent;
  AccountApprovalConfirm?: AccountApprovalConfirm;
  AccountApprovalPending?: AccountApprovalPending;
  AccountProvisioning?: AccountProvisioning;
  ProvisionAccountInput?: ProvisionAccountInput;
  ProblemDetail?: ProblemDetail;
  Agent?: Agent;
  SubSkill?: SubSkill;
  RuleViolation?: RuleViolation;
  IsatvonSchemaResponse?: IsatvonSchemaResponse;
  WorkbenchTree?: WorkbenchTree;
  WorkbenchSubSkill?: WorkbenchSubSkill;
  SubSkillPatch?: SubSkillPatch;
  MacroSkillPatch?: MacroSkillPatch;
  SubSkillEditHistory?: SubSkillEditHistory;
  RegenerateRequest?: RegenerateRequest;
  GenerateRequest?: GenerateRequest;
  RegenerateInput?: RegenerateInput;
  ValidationReport?: ValidationReport;
  MacroExtraction?: MacroExtraction;
  MacroSkillOut?: MacroSkillOut;
  SubSkillExtraction?: SubSkillExtraction;
  BuildsResponse?: BuildsResponse;
  GatesResponse?: GatesResponse;
  BuildTimelineResponse?: BuildTimelineResponse;
  ReviewAnswer?: ReviewAnswer;
  SchemaReview?: SchemaReview;
  SchemaReviewAnswer?: SchemaReviewAnswer;
  SchemaReviewRequest?: SchemaReviewRequest;
  RequirementExtraction?: RequirementExtraction;
  RequirementList?: RequirementList;
  SchemaGapReport?: SchemaGapReport;
  SchemaFragmentRecord?: SchemaFragmentRecord;
  SmokePlan?: SmokePlan;
  HeldPatchResponse?: HeldPatchResponse;
  PatchDecision?: PatchDecision;
  PatchDecided?: PatchDecided;
  RequestChangeCreate?: RequestChangeCreate;
  RequestChangeAccepted?: RequestChangeAccepted;
  ChangeNoteList?: ChangeNoteList;
  ChangeNoteAnswer?: ChangeNoteAnswer;
  WorkflowSchemaSql?: WorkflowSchemaSql;
  SchemaSqlSourcePut?: SchemaSqlSourcePut;
  Isa14Manifest?: Isa14Manifest;
  SkillManifest?: SkillManifest;
  WorkflowManifest?: WorkflowManifest;
  LoopSpec?: LoopSpec;
  SrimRuntimeDefaults?: SrimRuntimeDefaults;
  SrimDefaultsView?: SrimDefaultsView;
  ObservabilitySignal?: ObservabilitySignal;
  ObservabilityView?: ObservabilityView;
  LicenseRow?: LicenseRow;
  Licenses?: Licenses;
  LicensesView?: LicensesView;
  EvalSuite?: EvalSuite;
  EvalsView?: EvalsView;
  LlmSlotModel?: LlmSlotModel;
  LlmSlotsView?: LlmSlotsView;
  SettingRow?: SettingRow;
  SystemSettings?: SystemSettings;
  SystemSettingsView?: SystemSettingsView;
  EmailPolicyPut?: EmailPolicyPut;
  EmailPolicyView?: EmailPolicyView;
  EmailPolicyImpactItem?: EmailPolicyImpactItem;
  EmailPolicyImpact?: EmailPolicyImpact;
  ManifestVersionList?: ManifestVersionList;
  ManifestView?: ManifestView;
  ReadmeTab?: ReadmeTab;
  OrganizationPayload?: OrganizationPayload;
  RulesPayload?: RulesPayload;
  AgentsPayload?: AgentsPayload;
  SkillsPayload?: SkillsPayload;
  ToolingPayload?: ToolingPayload;
  FiletypePayload?: FiletypePayload;
  RagReference?: RagReference;
  SowDocument?: SowDocument;
  SowOverview?: SowOverview;
  SowVersionList?: SowVersionList;
  SowVersionDetail?: SowVersionDetail;
  SowSaveRequest?: SowSaveRequest;
  SowDiff?: SowDiff;
  SowRegenerateRequest?: SowRegenerateRequest;
  SowApproveRequest?: SowApproveRequest;
  SowApproval?: SowApproval;
  SowCitationDetail?: SowCitationDetail;
  CodeAttemptList?: CodeAttemptList;
  CodeFileView?: CodeFileView;
  CodeDiff?: CodeDiff;
  WorkflowCodeTree?: WorkflowCodeTree;
  WorkflowFileView?: WorkflowFileView;
  SowNewVersionRequest?: SowNewVersionRequest;
  SowRevertRequest?: SowRevertRequest;
  SowImpact?: SowImpact;
  Run?: Run;
  RunAccepted?: RunAccepted;
  RuntimeRegistry?: RuntimeRegistry;
  StateMachineStates?: StateMachineStates;
  Tenant?: Tenant;
  Me?: Me;
  UserInvite?: UserInvite;
  UserPatch?: UserPatch;
  TenantUser?: TenantUser;
  Invitation?: Invitation;
  InvitationCreate?: InvitationCreate;
  InvitationAccept?: InvitationAccept;
  InvitationList?: InvitationList;
  InvitationAccepted?: InvitationAccepted;
  Project?: Project;
  ProjectCreate?: ProjectCreate;
  ProjectPatch?: ProjectPatch;
  ProjectGoalPut?: ProjectGoalPut;
  ProjectGoalOut?: ProjectGoalOut;
  AssistantThreadPut?: AssistantThreadPut;
  AssistantThread?: AssistantThread;
  ProjectMembersPut?: ProjectMembersPut;
  ProjectMembers?: ProjectMembers;
  PipelineTimeline?: PipelineTimeline;
  WorkflowSummary?: WorkflowSummary;
  WorkflowRename?: WorkflowRename;
  UploadRequest?: UploadRequest;
  UploadToken?: UploadToken;
  ScanOutcome?: ScanOutcome;
  ParsedDocument?: ParsedDocument;
  ParseReport?: ParseReport;
  ParseOutcome?: ParseOutcome;
  OcrPage?: OcrPage;
  RelevanceAnswer?: RelevanceAnswer;
  MasterEntryCreate?: MasterEntryCreate;
  MasterVersionCreate?: MasterVersionCreate;
  MasterEntry?: MasterEntry;
  FiletypeInfo?: FiletypeInfo;
  MastersSnapshot?: MastersSnapshot;
  InclusionReport?: InclusionReport;
  ImportReport?: ImportReport;
  MasterTypes?: MasterTypes;
  MasterDocumentUpload?: MasterDocumentUpload;
  MasterDocumentPatch?: MasterDocumentPatch;
  MasterDocumentOut?: MasterDocumentOut;
  MasterDocumentList?: MasterDocumentList;
  MasterFileParseResult?: MasterFileParseResult;
  MastersImportAccepted?: MastersImportAccepted;
  MastersScanStatus?: MastersScanStatus;
  OrganizationPayloadV03?: OrganizationPayloadV03;
  RulesPayloadV03?: RulesPayloadV03;
  AgentsPayloadV03?: AgentsPayloadV03;
  SkillsPayloadV03?: SkillsPayloadV03;
  ToolingPayloadV03?: ToolingPayloadV03;
  MasterList?: MasterList;
  MasterBulkRequest?: MasterBulkRequest;
  MasterBulkReport?: MasterBulkReport;
  MasterSamplesReport?: MasterSamplesReport;
  RuleRejectRequest?: RuleRejectRequest;
  RuleMergeRequest?: RuleMergeRequest;
  DuplicateDismissRequest?: DuplicateDismissRequest;
  RuleSummary?: RuleSummary;
  RuleHistory?: RuleHistory;
  RuleReview?: RuleReview;
  RuleHygiene?: RuleHygiene;
  RuleCounts?: RuleCounts;
  RbacMatrix?: RbacMatrix;
  Guardrails?: Guardrails;
  GuardrailLists?: GuardrailLists;
  CostingTables?: CostingTables;
  DocumentOut?: DocumentOut;
  DocumentAccess?: DocumentAccess;
  PurgeTarget?: PurgeTarget;
  PurgeRequest?: PurgeRequest;
  PurgeResult?: PurgeResult;
  CleanupResult?: CleanupResult;
  Notification?: Notification;
  AuditEntry?: AuditEntry;
  BundleManifest?: BundleManifest;
  OkfEntity?: OkfEntity;
  OkfRelation?: OkfRelation;
  OkfChunk?: OkfChunk;
  BundleCoverage?: BundleCoverage;
  KnowledgeVersionList?: KnowledgeVersionList;
  KnowledgeGraphPage?: KnowledgeGraphPage;
  KnowledgeNodeDetail?: KnowledgeNodeDetail;
  KnowledgeDiff?: KnowledgeDiff;
  KnowledgeVerifyOut?: KnowledgeVerifyOut;
  MockDefinition?: MockDefinition;
  MockRunSetup?: MockRunSetup;
  MockJournal?: MockJournal;
  TestgenOutput?: TestgenOutput;
  TestsResponse?: TestsResponse;
  CasePut?: CasePut;
  CasePost?: CasePost;
  Suite?: Suite;
  TestRunOut?: TestRunOut;
  TestRunsResponse?: TestRunsResponse;
  TestRunTraces?: TestRunTraces;
  LlmCacheInvalidate?: LlmCacheInvalidate;
  LlmCacheInvalidated?: LlmCacheInvalidated;
  LlmUsage?: LlmUsage;
  LlmUsageStage?: LlmUsageStage;
  Preflight?: Preflight;
  PreflightCheck?: PreflightCheck;
  SandboxLimits?: SandboxLimits;
  EgressPolicy?: EgressPolicy;
  EgressEvent?: EgressEvent;
  SandboxRun?: SandboxRun;
  RunnerRequest?: RunnerRequest;
  RunnerOutputs?: RunnerOutputs;
  RepoDecision?: RepoDecision;
  RepoCatalog?: RepoCatalog;
  RepoOverlay?: RepoOverlay;
  RepoScanReport?: RepoScanReport;
  RepoScoutAnswer?: RepoScoutAnswer;
  RepoQuestion?: RepoQuestion;
  RepoAnswerRequest?: RepoAnswerRequest;
  RepoAnswered?: RepoAnswered;
  RepoQuestions?: RepoQuestions;
  RegisteredWorkflow?: RegisteredWorkflow;
  StagingStatus?: StagingStatus;
  CommitStatus?: CommitStatus;
  CommitAccepted?: CommitAccepted;
  StagingStartRequest?: StagingStartRequest;
  StagingStartResult?: StagingStartResult;
  WorkflowRepositories?: WorkflowRepositories;
  WorkflowVersionList?: WorkflowVersionList;
  NewVersionRequest?: NewVersionRequest;
  NewVersionStarted?: NewVersionStarted;
  CertificationTree?: CertificationTree;
  WorkflowVersionDetail?: WorkflowVersionDetail;
  VersionDiff?: VersionDiff;
  ExportAccepted?: ExportAccepted;
  BudgetCaps?: BudgetCaps;
  BudgetState?: BudgetState;
  ProjectTokenCaps?: ProjectTokenCaps;
  TokenMeter?: TokenMeter;
  RaiseCap?: RaiseCap;
  Connection?: Connection;
  ConnectionList?: ConnectionList;
  ConnectionValueIn?: ConnectionValueIn;
  ConnectionValueResult?: ConnectionValueResult;
  ConnectionUpdate?: ConnectionUpdate;
  ConnectionTestResult?: ConnectionTestResult;
  Readiness?: Readiness;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PrivilegedAccountIntent".
 */
export interface PrivilegedAccountIntent {
  purpose: "CREATE" | "PROMOTE";
  target_email: string;
  target_role: "sbam-admin" | "super-admin";
  tenant_id?: string | null;
  target_user_id?: string | null;
  /**
   * @maxItems 100
   */
  project_ids?: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AccountApprovalConfirm".
 */
export interface AccountApprovalConfirm {
  intent_id: string;
  /**
   * Pattern: `^[0-9]{6}$`
   */
  code: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AccountApprovalPending".
 */
export interface AccountApprovalPending {
  intent_id: string;
  state?: "PENDING";
  expires_at: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AccountProvisioning".
 */
export interface AccountProvisioning {
  operation_id: string;
  state: ProvisioningState;
}
/**
 * Temporal history holds this ID only. The activity loads protected state from PostgreSQL.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProvisionAccountInput".
 */
export interface ProvisionAccountInput {
  operation_id: string;
}
/**
 * `application/problem+json` body returned for every 4xx/5xx response.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProblemDetail".
 */
export interface ProblemDetail {
  type?: string;
  title: string;
  status: number;
  detail?: string | null;
  code: ErrorCode;
  errors?: FieldError[];
  correlation_id: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FieldError".
 */
export interface FieldError {
  /**
   * Dotted path of the offending field, e.g. 'limit'
   */
  path: string;
  message: string;
  diff?: StructureDiff | null;
}
/**
 * How an uploaded layout differs from the frozen one (workbook import, E3.3).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StructureDiff".
 */
export interface StructureDiff {
  tab: string;
  expected: string | null;
  actual: string | null;
  kind: DiffKind;
}
/**
 * An Agent (TD: Macro Skill): a major module of the solution, made of ordered Sub-Skills.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Agent".
 */
export interface Agent {
  macro_category: string;
  name: string;
  description: string;
  order: number;
  sow_refs: string[];
  agent_ref?: string | null;
  /**
   * @minItems 1
   */
  sub_skills: [SubSkill, ...SubSkill[]];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SubSkill".
 */
export interface SubSkill {
  skill_metadata: SkillMetadata;
  isatvon_definition: IsatvonDefinition;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SkillMetadata".
 */
export interface SkillMetadata {
  macro_category: string;
  skill_id: string;
  skill_name: string;
  skill_ref?: string | null;
  rule_refs?: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "IsatvonDefinition".
 */
export interface IsatvonDefinition {
  i_instructions: IInstructions;
  s_source: SSource;
  a_automation: AAutomation;
  t_tech_stack: TTechStack;
  v_variables: VVariables;
  o_outcome: OOutcome;
  n_notification: NNotification;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "IInstructions".
 */
export interface IInstructions {
  statement: string;
  trigger: string;
  action: string;
  check: string;
  bound: string;
  user_role: UserRole;
  task: Task;
  context: Context;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "UserRole".
 */
export interface UserRole {
  level: string;
  persona: string;
  authority: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Task".
 */
export interface Task {
  goal: string;
  method: string;
  /**
   * @minItems 1
   */
  steps: [string, ...string[]];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Context".
 */
export interface Context {
  background: string;
  topic: string;
  history?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SSource".
 */
export interface SSource {
  /**
   * @minItems 1
   */
  required_inputs: [string, ...string[]];
  fresh_state_parameters: string[];
  external_data?: ExternalData[] | null;
  ml_data?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ExternalData".
 */
export interface ExternalData {
  name: string;
  kind: ExternalKind;
  ref: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AAutomation".
 */
export interface AAutomation {
  orchestration_layer: string;
  trigger_mode: string;
  action_step: string;
  acceptance_check: string;
  srim_metadata: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TTechStack".
 */
export interface TTechStack {
  execution_layer: string;
  action_tool: string;
  fixed_check_tool: string;
  secondary_tools?: string[] | null;
  gateway_routing?: string | null;
  /**
   * @minItems 1
   */
  libraries: [Library, ...Library[]];
  source_repos?:
    | []
    | [SourceRepo]
    | [SourceRepo, SourceRepo]
    | [SourceRepo, SourceRepo, SourceRepo]
    | [SourceRepo, SourceRepo, SourceRepo, SourceRepo]
    | [SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo]
    | [SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo]
    | [SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo]
    | [SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo]
    | [SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo]
    | [
        SourceRepo,
        SourceRepo,
        SourceRepo,
        SourceRepo,
        SourceRepo,
        SourceRepo,
        SourceRepo,
        SourceRepo,
        SourceRepo,
        SourceRepo
      ]
    | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Library".
 */
export interface Library {
  package: string;
  version_constraint?: string | null;
}
/**
 * An open-source repository this Sub-Skill's code starts from (ADR 0028, decision 1).
 *
 * `commit` is empty until the fetcher resolves `ref` (a branch or tag) to one and pins it.
 * `licence` is data here (an SPDX id as the FDE or the catalog wrote it): the allowlist is
 * enforced when the repository is fetched, never by this contract.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SourceRepo".
 */
export interface SourceRepo {
  /**
   * Pattern: `^https://[A-Za-z0-9.-]+(:\d{1,5})?(/[^\s?#@]*)?$`
   */
  url: string;
  ref?: string | null;
  commit?: string | null;
  licence?: string | null;
  reason: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "VVariables".
 */
export interface VVariables {
  max_iterations: number;
  success_gate: string;
  no_op_condition: string;
  escalation_condition: string;
  budget_limit: string;
  tables: string[];
  parameters?: Parameter[] | null;
  secrets?: string[] | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Parameter".
 */
export interface Parameter {
  name: string;
  type: string;
  value?: JsonValue;
  default?: JsonValue;
  constraints?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "OOutcome".
 */
export interface OOutcome {
  json_schema: {
    [k: string]: JsonValue | undefined;
  };
  state_handoff_file: StateHandoffFile;
  success_criteria: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StateHandoffFile".
 */
export interface StateHandoffFile {
  table: string;
  mode: string;
  required_fields: string[];
  description: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "NNotification".
 */
export interface NNotification {
  ui_updates: string[];
  database_updates: string[];
  alerts: string[];
  next: string | null;
}
/**
 * One TD §10.4 finding: the rule number, the dotted path, a stable `code` (`ErrorCode`) and a
 * message. The message never quotes a secret value.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RuleViolation".
 */
export interface RuleViolation {
  rule: number;
  path: string;
  message: string;
  code?: ErrorCode;
}
/**
 * GET /schemas/isatvon/{version}.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "IsatvonSchemaResponse".
 */
export interface IsatvonSchemaResponse {
  version: string;
  json_schema: {
    [k: string]: unknown | undefined;
  };
  grid: Grid;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Grid".
 */
export interface Grid {
  column_groups: GridGroup[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GridGroup".
 */
export interface GridGroup {
  id: string;
  header: string;
  description: string;
  children: GridColumn[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GridColumn".
 */
export interface GridColumn {
  field_path: string;
  header: string;
  type: string;
  editor: Editor;
  required: boolean;
  editable: boolean;
  platform: boolean;
  enum?: string[] | null;
  min?: number | null;
  max?: number | null;
  width: number;
}
/**
 * `GET W/macro-skills`. `workflow_state` and `sow_approved` decide whether the grid is editable
 * and whether Generate can be offered; the server enforces both again (409/423).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkbenchTree".
 */
export interface WorkbenchTree {
  workflow_id: string;
  workflow_state: WorkflowState;
  sow_approved: boolean;
  macros: WorkbenchMacro[];
}
/**
 * A Macro Skill (contract `Agent`) with its Sub-Skills in order.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkbenchMacro".
 */
export interface WorkbenchMacro {
  id: string;
  macro_category: string;
  name: string;
  description: string;
  order: number;
  sub_skills: WorkbenchSubSkill[];
}
/**
 * One Sub-Skill row: ISATVON 1.4 content plus the platform fields the grid shows read-only.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkbenchSubSkill".
 */
export interface WorkbenchSubSkill {
  id: string;
  macro_id: string;
  state: SubSkillState;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  content_sha256: string;
  validation_errors?: RuleViolation[];
  sow_refs?: string[];
  sub_skill: SubSkill;
}
/**
 * `PATCH W/sub-skills/{sub_id}` (E8.4): a partial ISATVON 1.4 Sub-Skill and/or a new position.
 *
 * `changes` keys are dotted grid `field_path`s (e.g.
 * `isatvon_definition.v_variables.max_iterations`; a leading `isatvon.` is read as
 * `isatvon_definition.`); the server merges them into the row, revalidates and answers the whole
 * row. `order` moves the Sub-Skill within its Macro Skill (the server renumbers the rest
 * contiguously). Platform-owned fields (`skill_metadata.skill_id`, and a top-level `state`,
 * `content_sha256`, `validation_errors`, `sow_refs`, `id`) are not editable: the server answers
 * 422 `READ_ONLY` with the field's path, so unknown top-level keys are kept (not rejected here)
 * for it to name.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SubSkillPatch".
 */
export interface SubSkillPatch {
  changes?: {
    [k: string]: unknown | undefined;
  };
  order?: number | null;
  [k: string]: unknown | undefined;
}
/**
 * `PATCH W/macro-skills/{macro_id}` (E8.4). `order` renumbers the other Macro Skills
 * contiguously; the Macro Skill's `macro_category` and its Sub-Skills' ids never change.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MacroSkillPatch".
 */
export interface MacroSkillPatch {
  name?: string | null;
  description?: string | null;
  order?: number | null;
}
/**
 * `GET W/sub-skills/{sub_id}/edits`: oldest first, per changed field.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SubSkillEditHistory".
 */
export interface SubSkillEditHistory {
  sub_skill_id: string;
  edits: SubSkillEdit[];
}
/**
 * One changed field of an edit (`sub_skill_edits`): `path` is the grid `field_path`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SubSkillEdit".
 */
export interface SubSkillEdit {
  id: string;
  path: string;
  old: unknown;
  new: unknown;
  by: string;
  at: string;
}
/**
 * `POST W/macro-skills/{id}/regenerate` and `POST W/sub-skills/{id}/regenerate` (E8.4): an
 * optional short instruction the FDE typed, never document content.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RegenerateRequest".
 */
export interface RegenerateRequest {
  hint?: string | null;
}
/**
 * `POST W/generate` (#678, TD §8): the Sub-Skills to build; empty = every Sub-Skill, all of
 * which must then be VALID.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GenerateRequest".
 */
export interface GenerateRequest {
  /**
   * @maxItems 500
   */
  sub_skill_ids?: string[];
}
/**
 * `IsatvonRegenerate`'s input: ids only; no `sub_skill_id` re-extracts the Macro Skill.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RegenerateInput".
 */
export interface RegenerateInput {
  tenant_id: string;
  project_id: string;
  run_id: string;
  /**
   * Pattern: `^[A-Za-z0-9-]{1,64}$`
   */
  correlation_id: string;
  workflow_id: string;
  macro_skill_id: string;
  sub_skill_id?: string | null;
  hint?: string | null;
  actor_id: string;
}
/**
 * `POST W/isatvon/validate`: every Sub-Skill of the Workflow, revalidated.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ValidationReport".
 */
export interface ValidationReport {
  sub_skills: SubSkillValidation[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SubSkillValidation".
 */
export interface SubSkillValidation {
  id: string;
  state: SubSkillState;
  validation_errors?: RuleViolation[];
}
/**
 * The `sbam-isatvon` answer of pass 1 (prompt `isatvon-macros`).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MacroExtraction".
 */
export interface MacroExtraction {
  /**
   * @minItems 1
   * @maxItems 99
   */
  macros: [MacroProposal, ...MacroProposal[]];
}
/**
 * One Macro Skill as the model proposes it (a major module / functional area).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MacroProposal".
 */
export interface MacroProposal {
  name: string;
  description: string;
  /**
   * @minItems 1
   */
  sow_refs: [string, ...string[]];
  agent_ref?: string | null;
}
/**
 * A stored Macro Skill. `validation_errors` holds warnings SBAM recorded while storing it
 * (e.g. an `agent_ref` missing from the master snapshot, set to null).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MacroSkillOut".
 */
export interface MacroSkillOut {
  id: string;
  workflow_id: string;
  sow_version_id: string;
  /**
   * Pattern: `^MS(\d{2})_[A-Za-z0-9_]+$`
   */
  macro_category: string;
  name: string;
  description: string;
  order: number;
  sow_refs: string[];
  agent_ref: string | null;
  state: AgentState;
  validation_errors: string[];
}
/**
 * The `sbam-isatvon` answer of pass 2 for one Macro Skill (prompt `isatvon-sub-skills`).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SubSkillExtraction".
 */
export interface SubSkillExtraction {
  /**
   * @minItems 1
   * @maxItems 50
   */
  sub_skills: [SubSkillProposal, ...SubSkillProposal[]];
}
/**
 * One Sub-Skill as the model proposes it.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SubSkillProposal".
 */
export interface SubSkillProposal {
  /**
   * @minItems 1
   */
  sow_refs: [string, ...string[]];
  sub_skill: SubSkill;
}
/**
 * `GET W/builds`. `active` is true while any Sub-Skill is still building or testing; the UI
 * polls only then.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BuildsResponse".
 */
export interface BuildsResponse {
  workflow_id: string;
  workflow_state: WorkflowState;
  active: boolean;
  sub_skills: BuildRow[];
  workflow_gates?: {
    [k: string]: GateStatus | undefined;
  };
}
/**
 * One Sub-Skill's latest build: where it is, which attempt, and every gate's status.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BuildRow".
 */
export interface BuildRow {
  sub_skill_id: string;
  skill_id: string;
  skill_name: string;
  state: SubSkillState;
  stage: BuildStage;
  attempt?: number;
  gates?: {
    [k: string]: GateStatus | undefined;
  };
  loop_tests?: LoopTestsBadge | null;
  waiting_for?: WaitingFor | null;
}
/**
 * The 'Loop tests' cell of the Build & Test grid: `passed/total` and a state.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LoopTestsBadge".
 */
export interface LoopTestsBadge {
  state: TestRunState;
  passed: number;
  total: number;
}
/**
 * #931: what a build that is parked on the FDE waits for. Without it a Sub-Skill that waits
 * for the repository answer looks like BUILDING for days. Derived from the audit row
 * `repo_question_asked`; `reminders_sent` and `next_reminder_at` follow the build's own 3-day
 * reminder timer. `link` is the API resource that holds the question (`GET W/repo-questions`).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WaitingFor".
 */
export interface WaitingFor {
  kind: WaitingKind;
  since: string;
  question_kind?: RepoQuestionKind | null;
  reminders_sent?: number;
  next_reminder_at: string;
  link: string;
}
/**
 * `GET W/sub-skills/{sub_id}/gates?attempt=`: one attempt's gate results, in GateName order.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GatesResponse".
 */
export interface GatesResponse {
  sub_skill_id: string;
  attempt: number;
  gates: GateResult[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GateResult".
 */
export interface GateResult {
  gate: GateName;
  status: GateStatus;
  findings?: Finding[];
  tool_version?: string | null;
}
/**
 * One problem a gate found; the shape the build worker writes into `gate_results.findings`.
 * `file` / `line` point into the generated bundle, so the UI can open the Code Viewer there.
 * LIBRARIES findings (E9.3) name the `package`; `expected` is what was requested, `actual` the
 * registry's version (null when it has none) and `message` the guidance. The static gates
 * (E12.4) set `severity`; the AST gates leave it out.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Finding".
 */
export interface Finding {
  gate: GateName;
  code: string;
  message: string;
  file?: string | null;
  line?: number | null;
  col?: number | null;
  expected?: string | null;
  actual?: string | null;
  package?: string | null;
  severity?: SbamContracts_BuildDashboard__Severity | null;
}
/**
 * `GET W/timeline`: every Sub-Skill's latest build, oldest step first.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BuildTimelineResponse".
 */
export interface BuildTimelineResponse {
  workflow_id: string;
  workflow_state: WorkflowState;
  /**
   * Pattern: `^\d+\.\d{4}$`
   */
  cost_usd: string;
  sub_skills: SubSkillTimeline[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SubSkillTimeline".
 */
export interface SubSkillTimeline {
  sub_skill_id: string;
  skill_id: string;
  skill_name: string;
  state: SubSkillState;
  build_id?: string | null;
  build_no?: number | null;
  started_at?: string | null;
  last_activity_at?: string | null;
  current_stage?: string | null;
  code_attempts?: number;
  llm_calls?: number;
  tokens_in?: number;
  tokens_out?: number;
  /**
   * Pattern: `^\d+\.\d{4}$`
   */
  cost_usd?: string;
  failure?: TimelineFailure | null;
  steps?: TimelineStep[];
  stages?: StageTiming[];
}
/**
 * Why the build is parked or failed: the last transition's event and the failing gates.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TimelineFailure".
 */
export interface TimelineFailure {
  event: string;
  state: SubSkillState;
  at: string;
  failing_gates?: GateName[];
  findings?: TimelineFinding[];
}
/**
 * A gate finding by name only: which gate, which rule code, where. No message text.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TimelineFinding".
 */
export interface TimelineFinding {
  gate: GateName;
  code: string;
  file?: string | null;
  line?: number | null;
  package?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TimelineStep".
 */
export interface TimelineStep {
  seq: number;
  kind: StepKind;
  name: string;
  status: StepStatus;
  started_at: string;
  duration_ms?: number | null;
  cycle?: number | null;
  attempt?: number | null;
  from_state?: SubSkillState | null;
  to_state?: SubSkillState | null;
  alias?: string | null;
  calls?: number;
  tokens_in?: number;
  tokens_out?: number;
  /**
   * Pattern: `^\d+\.\d{4}$`
   */
  cost_usd?: string;
  findings?: TimelineFinding[];
}
/**
 * #1012: when one gate stage (or the sandbox testing stage) of a build attempt ran, passed
 * ones included. `finished_at` is when its last result was written; `started_at` is when the
 * stage before it finished (the code attempt for the first gate stage, the `tests_started`
 * transition for TESTING). A stage still running has no `finished_at`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StageTiming".
 */
export interface StageTiming {
  stage: BuildStage;
  cycle?: number;
  attempt?: number;
  started_at: string;
  finished_at?: string | null;
  status: StepStatus;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ReviewAnswer".
 */
export interface ReviewAnswer {
  verdict: ReviewVerdict;
  /**
   * @maxItems 20
   */
  findings?:
    | []
    | [ReviewFinding]
    | [ReviewFinding, ReviewFinding]
    | [ReviewFinding, ReviewFinding, ReviewFinding]
    | [ReviewFinding, ReviewFinding, ReviewFinding, ReviewFinding]
    | [ReviewFinding, ReviewFinding, ReviewFinding, ReviewFinding, ReviewFinding]
    | [ReviewFinding, ReviewFinding, ReviewFinding, ReviewFinding, ReviewFinding, ReviewFinding]
    | [ReviewFinding, ReviewFinding, ReviewFinding, ReviewFinding, ReviewFinding, ReviewFinding, ReviewFinding]
    | [
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding
      ]
    | [
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding
      ]
    | [
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding
      ]
    | [
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding
      ]
    | [
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding
      ]
    | [
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding
      ]
    | [
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding
      ]
    | [
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding
      ]
    | [
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding
      ]
    | [
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding
      ]
    | [
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding
      ]
    | [
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding
      ]
    | [
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding,
        ReviewFinding
      ];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ReviewFinding".
 */
export interface ReviewFinding {
  category: ReviewCategory;
  severity: SbamContracts_BuildDashboard__Severity;
  message: string;
  file?: string | null;
  line?: number | null;
  expected?: string | null;
}
/**
 * One review of one exact schema version, built by the platform; validators are the rules.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SchemaReview".
 */
export interface SchemaReview {
  review_id: string;
  schema_version: number;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  schema_sha256: string;
  review_type: ReviewType;
  round?: number;
  status: ReviewStatus;
  summary: string;
  coverage: Coverage;
  /**
   * @maxItems 2000
   */
  requirement_assessments?: RequirementAssessment[];
  /**
   * @maxItems 300
   */
  findings?: SchemaFinding[];
  repair_request: RepairRequest;
  recommendation: Recommendation;
  blocked_reason?: string | null;
  gap_assessment?: GapAssessment | null;
  previous_review_id?: string | null;
  /**
   * @maxItems 300
   */
  regressions?: string[];
  evidence_ledger?: EvidenceLedgerSummary | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Coverage".
 */
export interface Coverage {
  total_requirements: number;
  covered: number;
  partially_covered: number;
  not_covered: number;
  incorrectly_mapped: number;
  ambiguous: number;
  not_applicable: number;
}
/**
 * One data-bearing requirement and how the schema answers it.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RequirementAssessment".
 */
export interface RequirementAssessment {
  /**
   * Pattern: `^REQ-[0-9a-f]{12}$`
   */
  requirement_id: string;
  requirement: string;
  /**
   * @minItems 1
   * @maxItems 50
   */
  source_references: [SourceReference, ...SourceReference[]];
  skill_id?: string | null;
  subskill_id?: string | null;
  expected_table?: string | null;
  /**
   * @maxItems 100
   */
  expected_fields?: string[];
  /**
   * @maxItems 100
   */
  actual_mapping?: ActualMapping[];
  result: RequirementResult;
  explanation: string;
}
/**
 * Where a requirement or a finding comes from. Never invented: it must exist there.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SourceReference".
 */
export interface SourceReference {
  artifact_type: ArtifactType;
  artifact_id: string;
  location: string;
}
/**
 * Where the schema really keeps something.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ActualMapping".
 */
export interface ActualMapping {
  table: string;
  field?: string | null;
  actual_type?: string | null;
}
/**
 * A problem in the schema, traceable to the requirements it breaks.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SchemaFinding".
 */
export interface SchemaFinding {
  /**
   * Pattern: `^[A-Za-z0-9_-]{1,40}$`
   */
  finding_id: string;
  category: FindingCategory;
  severity: ReviewSeverity;
  title: string;
  description: string;
  expected_state: string;
  actual_state: string;
  proposed_change: ProposedChange;
  /**
   * @minItems 1
   * @maxItems 100
   *
   * Items: Pattern: `^REQ-[0-9a-f]{12}$`
   */
  requirement_ids: [string, ...string[]];
  /**
   * @maxItems 50
   */
  source_references?: SourceReference[];
  /**
   * @maxItems 100
   */
  affected_skills?: string[];
  /**
   * @maxItems 100
   */
  affected_subskills?: string[];
  /**
   * @maxItems 100
   */
  affected_tables?: string[];
  confidence: number;
  requires_clarification?: boolean;
}
/**
 * A recommendation for the separate repair step. It is never applied by the reviewer.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProposedChange".
 */
export interface ProposedChange {
  action: ProposedAction;
  table?: string | null;
  field?: string | null;
  suggested_type?: string | null;
  details: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepairRequest".
 */
export interface RepairRequest {
  required: boolean;
  /**
   * @maxItems 300
   */
  repair_instructions?: RepairInstruction[];
  /**
   * @maxItems 200
   */
  affected_tables?: string[];
  /**
   * @maxItems 200
   */
  affected_subskills?: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepairInstruction".
 */
export interface RepairInstruction {
  /**
   * Pattern: `^[A-Za-z0-9_-]{1,40}$`
   */
  finding_id: string;
  table: string;
  owner_subskill_id?: string | null;
  instruction: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Recommendation".
 */
export interface Recommendation {
  action: RecommendationAction;
  reason: string;
}
/**
 * The reviewer's verdict on a gap a coding agent reported (never taken at the agent's word).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GapAssessment".
 */
export interface GapAssessment {
  gap_id: string;
  verdict: GapVerdict;
  explanation: string;
  /**
   * @maxItems 50
   */
  existing_mapping?: ActualMapping[];
  /**
   * @maxItems 100
   */
  affected_tables?: string[];
  /**
   * @maxItems 100
   */
  affected_subskills?: string[];
  /**
   * @maxItems 500
   */
  affected_tasks?: string[];
}
/**
 * Proof that all the customer evidence was read: every unit accounted for, none dropped.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EvidenceLedgerSummary".
 */
export interface EvidenceLedgerSummary {
  units: number;
  batches: number;
  accounted: number;
  /**
   * @maxItems 2000
   */
  documents?: DocumentLedger[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DocumentLedger".
 */
export interface DocumentLedger {
  document_version_id: string;
  units: number;
  accounted: number;
}
/**
 * The reviewer model's analysis. The platform derives the record (`SchemaReview`) from it.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SchemaReviewAnswer".
 */
export interface SchemaReviewAnswer {
  summary: string;
  /**
   * @maxItems 2000
   */
  requirement_assessments?: RequirementAssessment[];
  /**
   * @maxItems 300
   */
  findings?: SchemaFinding[];
  gap_assessment?: GapAssessment | null;
  blocked_reason?: string | null;
}
/**
 * What one review is asked to look at: versioned and traceable, by reference not by copy.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SchemaReviewRequest".
 */
export interface SchemaReviewRequest {
  review_id: string;
  review_type: ReviewType;
  workflow_id: string;
  schema_version: number;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  schema_sha256: string;
  schema_storage_key: string;
  dialect?: "postgresql-16";
  structural: StructuralReport;
  sow_version_id: string;
  knowledge_version_id?: string | null;
  /**
   * @maxItems 500
   */
  sub_skill_ids?: string[];
  requirement_list_sha256?: string | null;
  previous_review_id?: string | null;
  round?: number;
  gap?: SchemaGapReport | null;
}
/**
 * The deterministic check's result, passed on unchanged: the reviewer never repeats it.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StructuralReport".
 */
export interface StructuralReport {
  status: GateStatus;
  /**
   * @maxItems 500
   */
  findings?: Finding[];
}
/**
 * A coding agent's report that the approved schema lacks something. A claim, not a change.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SchemaGapReport".
 */
export interface SchemaGapReport {
  event_type?: "SCHEMA_GAP";
  gap_id: string;
  schema_version: number;
  task_id: string;
  skill_id: string;
  subskill_id: string;
  table: string;
  missing_field: string;
  expected_type: string;
  business_reason: string;
  /**
   * @maxItems 50
   */
  requirement_references?: string[];
  code_evidence: string;
  /**
   * @maxItems 500
   */
  affected_tasks?: string[];
}
/**
 * The answer for one evidence batch: requirements, and a ledger line per unit shown.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RequirementExtraction".
 */
export interface RequirementExtraction {
  /**
   * @maxItems 2000
   */
  requirements?: ExtractedRequirement[];
  /**
   * @maxItems 5000
   */
  ledger?: EvidenceLedgerEntry[];
}
/**
 * A data-bearing requirement found in the evidence. The platform assigns its id.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ExtractedRequirement".
 */
export interface ExtractedRequirement {
  text: string;
  /**
   * @minItems 1
   * @maxItems 50
   */
  source_references: [SourceReference, ...SourceReference[]];
  skill_id?: string | null;
  subskill_id?: string | null;
  expected_table?: string | null;
  /**
   * @maxItems 100
   */
  expected_fields?: string[];
  persistence?: RequirementPersistence;
  mandatory?: boolean | null;
  unique?: boolean | null;
  type_hint?: string | null;
  /**
   * @maxItems 50
   */
  relationships?: string[];
}
/**
 * What the reviewer concluded about one evidence unit it was shown.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EvidenceLedgerEntry".
 */
export interface EvidenceLedgerEntry {
  evidence_id: string;
  disposition: EvidenceDisposition;
  /**
   * @maxItems 100
   */
  requirement_indexes?: number[];
}
/**
 * The merged, de-duplicated requirements of a review, re-used by every later round.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RequirementList".
 */
export interface RequirementList {
  /**
   * @maxItems 2000
   */
  requirements?: StoredRequirement[];
  ledger: EvidenceLedgerSummary;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  list_sha256: string;
}
/**
 * An extracted requirement with its stable id (same text and sources, same id).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StoredRequirement".
 */
export interface StoredRequirement {
  text: string;
  /**
   * @minItems 1
   * @maxItems 50
   */
  source_references: [SourceReference, ...SourceReference[]];
  skill_id?: string | null;
  subskill_id?: string | null;
  expected_table?: string | null;
  /**
   * @maxItems 100
   */
  expected_fields?: string[];
  persistence?: RequirementPersistence;
  mandatory?: boolean | null;
  unique?: boolean | null;
  type_hint?: string | null;
  /**
   * @maxItems 50
   */
  relationships?: string[];
  /**
   * Pattern: `^REQ-[0-9a-f]{12}$`
   */
  requirement_id: string;
}
/**
 * The accepted fragments of one schema version: a repair reuses unaffected ones as they are.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SchemaFragmentRecord".
 */
export interface SchemaFragmentRecord {
  version_id: string;
  workflow_id: string;
  schema_version: number;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  schema_sha256: string;
  base_sha256?: string | null;
  /**
   * @maxItems 500
   */
  fragments?: FragmentRef[];
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  record_sha256: string;
}
/**
 * One Sub-Skill's accepted DDL fragment: inline when small, else a StorageBackend reference.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FragmentRef".
 */
export interface FragmentRef {
  owner_subskill_id: string;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  sha256: string;
  /**
   * @minItems 1
   * @maxItems 200
   */
  tables: [string, ...string[]];
  sql?: string | null;
  storage_key?: string | null;
  size: number;
  generation?: FragmentGeneration | null;
}
/**
 * How a fragment was produced, for the record.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FragmentGeneration".
 */
export interface FragmentGeneration {
  prompt_id: string;
  prompt_version: string;
  alias: string;
  model?: string | null;
  round?: number;
  repair?: boolean;
}
/**
 * Sample rows and reads for one Sub-Skill, validated by a deterministic harness first.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SmokePlan".
 */
export interface SmokePlan {
  subskill_id: string;
  /**
   * @maxItems 200
   */
  rows?: SmokeRow[];
  /**
   * @minItems 1
   * @maxItems 20
   */
  queries:
    | [SmokeQuery]
    | [SmokeQuery, SmokeQuery]
    | [SmokeQuery, SmokeQuery, SmokeQuery]
    | [SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery]
    | [SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery]
    | [SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery]
    | [SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery]
    | [SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery]
    | [SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery, SmokeQuery]
    | [
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery
      ]
    | [
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery
      ]
    | [
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery
      ]
    | [
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery
      ]
    | [
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery
      ]
    | [
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery
      ]
    | [
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery
      ]
    | [
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery
      ]
    | [
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery
      ]
    | [
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery
      ]
    | [
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery,
        SmokeQuery
      ];
  /**
   * @maxItems 20
   */
  rejects?:
    | []
    | [SmokeReject]
    | [SmokeReject, SmokeReject]
    | [SmokeReject, SmokeReject, SmokeReject]
    | [SmokeReject, SmokeReject, SmokeReject, SmokeReject]
    | [SmokeReject, SmokeReject, SmokeReject, SmokeReject, SmokeReject]
    | [SmokeReject, SmokeReject, SmokeReject, SmokeReject, SmokeReject, SmokeReject]
    | [SmokeReject, SmokeReject, SmokeReject, SmokeReject, SmokeReject, SmokeReject, SmokeReject]
    | [SmokeReject, SmokeReject, SmokeReject, SmokeReject, SmokeReject, SmokeReject, SmokeReject, SmokeReject]
    | [
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject
      ]
    | [
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject
      ]
    | [
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject
      ]
    | [
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject
      ]
    | [
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject
      ]
    | [
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject
      ]
    | [
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject
      ]
    | [
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject
      ]
    | [
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject
      ]
    | [
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject
      ]
    | [
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject
      ]
    | [
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject,
        SmokeReject
      ];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SmokeRow".
 */
export interface SmokeRow {
  table: string;
  values: {
    [k: string]: string | number | boolean | null | undefined;
  };
}
/**
 * One read a Sub-Skill needs. The harness accepts only a single plain SELECT.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SmokeQuery".
 */
export interface SmokeQuery {
  purpose: string;
  sql: string;
  must_return_rows?: boolean;
  /**
   * @minItems 1
   * @maxItems 50
   *
   * Items: Pattern: `^REQ-[0-9a-f]{12}$`
   */
  requirement_ids: [string, ...string[]];
}
/**
 * A write the schema must refuse (a missing mandatory field, a duplicate key).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SmokeReject".
 */
export interface SmokeReject {
  purpose: string;
  sql: string;
  /**
   * @minItems 1
   * @maxItems 50
   *
   * Items: Pattern: `^REQ-[0-9a-f]{12}$`
   */
  requirement_ids: [string, ...string[]];
}
/**
 * `held` is null when no patch is waiting (none was proposed, or it was already decided).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "HeldPatchResponse".
 */
export interface HeldPatchResponse {
  held?: HeldPatch | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "HeldPatch".
 */
export interface HeldPatch {
  sub_skill_id: string;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  content_sha256: string;
  attempt: number;
  failed_gate: string;
  rationale: string;
  /**
   * @maxItems 50
   */
  changed_paths?: string[];
  /**
   * @maxItems 50
   */
  ops?: HeldPatchOp[];
  isatvon_sha256_before: string;
  isatvon_sha256_after: string;
}
/**
 * One RFC 6902 operation, as the build recorded it. `value` is empty for `remove`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "HeldPatchOp".
 */
export interface HeldPatchOp {
  op: "add" | "remove" | "replace" | "test";
  path: string;
  value?: JsonValue;
}
/**
 * Body of both decisions. A reason is optional for accepting and recorded for rejecting.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PatchDecision".
 */
export interface PatchDecision {
  reason?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PatchDecided".
 */
export interface PatchDecided {
  sub_skill_id: string;
  build_no: number;
  decision: "ACCEPTED" | "REJECTED";
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RequestChangeCreate".
 */
export interface RequestChangeCreate {
  sub_skill_id: string;
  note: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RequestChangeAccepted".
 */
export interface RequestChangeAccepted {
  note: ChangeNote;
  run?: Run | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ChangeNote".
 */
export interface ChangeNote {
  id: string;
  sub_skill_id: string;
  workflow_version: string;
  note: string;
  status: ChangeNoteStatus;
  reason?: string | null;
  created_at: string;
}
/**
 * One Temporal execution as the API returns it (mirror of `temporal_runs`).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Run".
 */
export interface Run {
  id: string;
  /**
   * Pattern: `^(?:pipeline-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|ingest-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|build-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-[1-9][0-9]*|ping-sbam-(?:ingest|knowledge|llm|build|test|certify)-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|knowledge-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|sow-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|sow-export-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-(?:pdf|docx|md)|isatvon-regen-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|relevance-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|request-change-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|workflow-commit-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|masters-scan-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|knowledge-verify-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|export-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$`
   */
  temporal_workflow_id: string;
  temporal_run_id: string;
  /**
   * Workflow type name
   */
  type: string;
  subject_type: SubjectType;
  subject_id: string;
  state: RunState;
  current_stage?: string | null;
  last_error?: string | null;
  started_at: string;
  updated_at: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ChangeNoteList".
 */
export interface ChangeNoteList {
  notes?: ChangeNote[];
  used: number;
  limit?: number;
}
/**
 * What the classifier model answers. A MEANING answer carries the patch (RFC 6902, every
 * path under `/isatvon_definition/`); a CODE answer carries none.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ChangeNoteAnswer".
 */
export interface ChangeNoteAnswer {
  outcome: ChangeNoteOutcome;
  rationale: string;
  isatvon_patch?: HeldPatchOp[] | null;
}
/**
 * One version of a Workflow's schema.sql with its SCHEMA_SQL verdict. An uploaded base that no
 * build has applied yet is PENDING; `sql` is empty until then for a generated one.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowSchemaSql".
 */
export interface WorkflowSchemaSql {
  workflow_id: string;
  version: number;
  source: SchemaSource;
  source_document_id?: string | null;
  sha256?: string | null;
  tables?: string[];
  status: GateStatus;
  findings?: Finding[];
  sql?: string;
}
/**
 * `PUT W/schema-sql/source`: this project document (a parsed, clean `.sql`) is the base.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SchemaSqlSourcePut".
 */
export interface SchemaSqlSourcePut {
  document_id: string;
}
/**
 * The ISA14 Skill Manifest: exactly these five blocks.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Isa14Manifest".
 */
export interface Isa14Manifest {
  skill_metadata: ManifestSkillMetadata;
  isatvon_definition: Isa14Definition;
  srim_runtime_definition: SrimRuntimeDefinition;
  contracts: ManifestContracts;
  governance: Governance;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ManifestSkillMetadata".
 */
export interface ManifestSkillMetadata {
  macro_category: string;
  skill_id: string;
  skill_name: string;
  skill_type: string;
  reusable: boolean;
  version: string;
  status: string;
  owner: string;
  created_at: string;
  updated_at: string;
}
/**
 * `isatvon_definition` as exported: ISA14's flat shape (`i_instructions` is one string).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Isa14Definition".
 */
export interface Isa14Definition {
  i_instructions: string;
  s_source: FlatSource;
  a_automation: FlatAutomation;
  t_tech_stack: FlatTechStack;
  v_variables: FlatVariables;
  o_outcome: FlatOutcome;
  n_notification: FlatNotification;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FlatSource".
 */
export interface FlatSource {
  /**
   * @minItems 1
   */
  required_inputs: [string, ...string[]];
  fresh_state_parameters: string[];
  external_data?: ExternalData[] | null;
  ml_data?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FlatAutomation".
 */
export interface FlatAutomation {
  orchestration_layer: string;
  action_step: string;
  acceptance_check: string;
  trigger_mode?: string | null;
  srim_metadata?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FlatTechStack".
 */
export interface FlatTechStack {
  execution_layer: string;
  action_tool: string;
  fixed_check_tool: string;
  secondary_tools?: string[] | null;
  gateway_routing?: string | null;
  libraries?: Library[] | null;
  source_repos?:
    | []
    | [SourceRepo]
    | [SourceRepo, SourceRepo]
    | [SourceRepo, SourceRepo, SourceRepo]
    | [SourceRepo, SourceRepo, SourceRepo, SourceRepo]
    | [SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo]
    | [SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo]
    | [SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo]
    | [SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo]
    | [SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo, SourceRepo]
    | [
        SourceRepo,
        SourceRepo,
        SourceRepo,
        SourceRepo,
        SourceRepo,
        SourceRepo,
        SourceRepo,
        SourceRepo,
        SourceRepo,
        SourceRepo
      ]
    | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FlatVariables".
 */
export interface FlatVariables {
  max_iterations: number;
  success_gate: string;
  no_op_condition: string;
  escalation_condition: string;
  budget_limit: string;
  tables?: string[] | null;
  parameters?: Parameter[] | null;
  secrets?: string[] | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FlatOutcome".
 */
export interface FlatOutcome {
  json_schema: {
    [k: string]: JsonValue | undefined;
  };
  state_handoff_file: StateHandoffFile | string;
  success_criteria?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FlatNotification".
 */
export interface FlatNotification {
  ui_updates: string[];
  database_updates: string[];
  alerts: string[];
  next?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SrimRuntimeDefinition".
 */
export interface SrimRuntimeDefinition {
  orchestration: Orchestration;
  execution: Execution;
  gateway: Gateway;
  persistence: Persistence;
  audit: Audit;
  ui: RuntimeUi;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Orchestration".
 */
export interface Orchestration {
  router: string;
  trigger: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Execution".
 */
export interface Execution {
  engine: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Gateway".
 */
export interface Gateway {
  route_via: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Persistence".
 */
export interface Persistence {
  database: string;
  table: string;
  action: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Audit".
 */
export interface Audit {
  telemetry: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RuntimeUi".
 */
export interface RuntimeUi {
  target: string;
  method: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ManifestContracts".
 */
export interface ManifestContracts {
  input_schema: JsonSchemaObject;
  output_schema: JsonSchemaObject;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "JsonSchemaObject".
 */
export interface JsonSchemaObject {
  type: "object";
  properties: {
    [k: string]:
      | {
          [k: string]: JsonValue | undefined;
        }
      | undefined;
  };
  required?: string[] | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Governance".
 */
export interface Governance {
  deterministic_hash: string;
  lifecycle: Lifecycle;
  versioning: Versioning;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Lifecycle".
 */
export interface Lifecycle {
  state: string;
  approval_required_for_change: boolean;
  immutable_after_approval: boolean;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Versioning".
 */
export interface Versioning {
  major: number;
  minor: number;
  patch: number;
}
/**
 * The Sub-Skill manifest SBAM writes: ISA14 blocks + `sbam_build_record` (TD §11.1).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SkillManifest".
 */
export interface SkillManifest {
  skill_metadata: SbamSkillMetadata;
  isatvon_definition: Isa14Definition;
  srim_runtime_definition: SrimRuntimeDefinition;
  contracts: ManifestContracts;
  governance: Governance;
  sbam_build_record: SbamBuildRecord;
}
/**
 * `skill_metadata` as SBAM writes it; ids, version and enums are visible in the JSON Schema.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SbamSkillMetadata".
 */
export interface SbamSkillMetadata {
  /**
   * Pattern: `^MS(\d{2})_[A-Za-z0-9_]+$`
   */
  macro_category: string;
  /**
   * Pattern: `^MS(\d{2})\.(\d+)_[A-Za-z0-9_]+$`
   */
  skill_id: string;
  skill_name: string;
  skill_type: "Deterministic_Loopy_MCP";
  reusable: boolean;
  /**
   * Pattern: `^\d+\.0\.\d+$`
   */
  version: string;
  status: ManifestStatus;
  owner: string;
  created_at: string;
  updated_at: string;
}
/**
 * Platform-only provenance and build evidence. Never accepted from the FDE or an LLM.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SbamBuildRecord".
 */
export interface SbamBuildRecord {
  isatvon_framework_version: "1.4";
  isatvon_detail: IsatvonDefinition;
  ids: BuildIds;
  provenance: Provenance;
  build: Build;
  evidence?: Evidence | null;
  certification?: Certification | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BuildIds".
 */
export interface BuildIds {
  tenant_id: string;
  project_id: string;
  workflow_id: string;
  sub_skill_id: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Provenance".
 */
export interface Provenance {
  sow_version_id: string;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  sow_sha256: string;
  approved_at: string;
  approved_by: string;
  knowledge_version_id: string;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  okf_sha256: string;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  master_snapshot_sha256: string;
  /**
   * @minItems 1
   */
  sow_refs: [string, ...string[]];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Build".
 */
export interface Build {
  template: TemplateRef;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  runtime_image_digest: string;
  libraries: Library[];
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  schema_sql_sha256: string;
  repos?:
    | []
    | [RepoOverlay]
    | [RepoOverlay, RepoOverlay]
    | [RepoOverlay, RepoOverlay, RepoOverlay]
    | [RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay]
    | [RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay]
    | [RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay]
    | [RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay]
    | [RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay, RepoOverlay]
    | [
        RepoOverlay,
        RepoOverlay,
        RepoOverlay,
        RepoOverlay,
        RepoOverlay,
        RepoOverlay,
        RepoOverlay,
        RepoOverlay,
        RepoOverlay
      ]
    | [
        RepoOverlay,
        RepoOverlay,
        RepoOverlay,
        RepoOverlay,
        RepoOverlay,
        RepoOverlay,
        RepoOverlay,
        RepoOverlay,
        RepoOverlay,
        RepoOverlay
      ]
    | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TemplateRef".
 */
export interface TemplateRef {
  name: string;
  version: string;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  sha256: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoOverlay".
 */
export interface RepoOverlay {
  /**
   * Pattern: `^https://[A-Za-z0-9.-]+(:\d{1,5})?(/[^\s?#@]*)?$`
   */
  url: string;
  /**
   * Pattern: `^([0-9a-f]{40}|[0-9a-f]{64})$`
   */
  commit: string;
  licence?: string | null;
  scan_report_sha256?: string | null;
  repo_dir: string;
  /**
   * @maxItems 20
   */
  licence_files?:
    | []
    | [string]
    | [string, string]
    | [string, string, string]
    | [string, string, string, string]
    | [string, string, string, string, string]
    | [string, string, string, string, string, string]
    | [string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string, string, string]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ];
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  vendor_tree_sha256: string;
  /**
   * @maxItems 50
   */
  patches?: PatchRecord[];
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  patched_tree_sha256: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PatchRecord".
 */
export interface PatchRecord {
  path: string;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  sha256: string;
  reason: string;
  /**
   * @minItems 1
   * @maxItems 100
   */
  files: [string, ...string[]];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Evidence".
 */
export interface Evidence {
  code_attempt_id: string;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  bundle_sha256: string;
  gates: JsonValue[];
  test_run_id: string;
  sandbox_run_id: string;
  passed_cases: number;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Certification".
 */
export interface Certification {
  state: CertificationState;
  certified_at: string;
  reused_from?: string | null;
}
/**
 * The final SBAM output for one Workflow (TD §11.3). Without `certification` it is the build's
 * draft (E9.5): bundle and certification ids may still be null. Once certified, none may be.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowManifest".
 */
export interface WorkflowManifest {
  schema_version: "sbam-workflow-manifest/1.0";
  ids: WorkflowIds;
  name: string;
  objective: string;
  version: string;
  previous_version?: string | null;
  provenance: Provenance;
  isatvon_framework_version: "1.4";
  /**
   * @minItems 1
   */
  macro_skills: [WorkflowAgent, ...WorkflowAgent[]];
  schema_sql: SchemaSql;
  dag: Dag;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  runtime_image_digest: string;
  mcp_server?: McpServerEntry | null;
  ui_bundle?: UiBundleEntry | null;
  evidence_index?: EvidenceEntry[];
  certification?: WorkflowCertification | null;
  integrity: Integrity;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowIds".
 */
export interface WorkflowIds {
  tenant_id: string;
  project_id: string;
  workflow_id: string;
}
/**
 * One Agent (TD: Macro Skill) of the Workflow and its Sub-Skills, certified once frozen.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowAgent".
 */
export interface WorkflowAgent {
  macro_category: string;
  name: string;
  agent_ref?: string | null;
  certification_id: string | null;
  /**
   * @minItems 1
   */
  skills: [WorkflowSkill, ...WorkflowSkill[]];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowSkill".
 */
export interface WorkflowSkill {
  skill_id: string;
  /**
   * Pattern: `^sha256:[0-9a-f]{64}$`
   */
  deterministic_hash: string;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  manifest_sha256: string;
  bundle_sha256: string | null;
  certification_id: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SchemaSql".
 */
export interface SchemaSql {
  artifact_key: string;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  sha256: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Dag".
 */
export interface Dag {
  nodes: {
    [k: string]: JsonValue | undefined;
  }[];
  edges: {
    [k: string]: JsonValue | undefined;
  }[];
}
/**
 * The single FastMCP server that holds every Sub-Skill's tools, built into one image (C-50 is
 * kept: every Sub-Skill has both an action and a check tool). `registry_id` is empty until the
 * server is registered in Bifrost, which happens only after certification.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "McpServerEntry".
 */
export interface McpServerEntry {
  /**
   * Pattern: `^wf_[a-z0-9]+(_[a-z0-9]+)*$`
   */
  name: string;
  version: string;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  image_digest: string;
  registry_id?: string | null;
  /**
   * @minItems 2
   */
  tools: [McpToolEntry, McpToolEntry, ...McpToolEntry[]];
}
/**
 * One tool of the Workflow server: the Action or the Fixed Check tool of one Sub-Skill.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "McpToolEntry".
 */
export interface McpToolEntry {
  /**
   * Pattern: `^MS\d{2}_\d+__(action|check)$`
   */
  name: string;
  skill_id: string;
  role: "action" | "check";
  input_schema: {
    [k: string]: JsonValue | undefined;
  };
  output_schema: {
    [k: string]: JsonValue | undefined;
  };
}
/**
 * The UI bundle BAM generated for the Workflow, packaged and certified with it. SRIM hosts and
 * shows this bundle and nothing else (ADR 0033). `digest` covers the packaged files, `entry_file`
 * is the page that loads first, `allowed_hosts` are the only hosts the UI may reach (it may be
 * empty: the UI then talks to its own workflow server only), and `workflow_server` is the name of
 * the `mcp_server` it belongs to.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "UiBundleEntry".
 */
export interface UiBundleEntry {
  version: string;
  /**
   * Pattern: `^sha256:[0-9a-f]{64}$`
   */
  digest: string;
  /**
   * Pattern: `^[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*\.html$`
   */
  entry_file: string;
  /**
   * @maxItems 50
   */
  allowed_hosts?: string[];
  /**
   * Pattern: `^wf_[a-z0-9]+(_[a-z0-9]+)*$`
   */
  workflow_server: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EvidenceEntry".
 */
export interface EvidenceEntry {
  level: string;
  subject: string;
  certification_id: string;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  sha256: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowCertification".
 */
export interface WorkflowCertification {
  state: CertificationState;
  certified_at: string;
  frozen_at?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Integrity".
 */
export interface Integrity {
  /**
   * Pattern: `^sha256:[0-9a-f]{64}$`
   */
  content_sha256: string;
}
/**
 * `loop_spec.json`: the five loop bounds in runtime form (the full compiler is #102).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LoopSpec".
 */
export interface LoopSpec {
  max_iterations: number;
  success_gate: string;
  no_op_condition: string;
  escalation_condition: string;
  budget_limit_ms: number;
  ui_update_template: string;
}
/**
 * A tenant's SRIM runtime blocks (TD §11.2, O-19): set by an Admin, never by the LLM. Every
 * block is required and every value a non-empty string, so a partial update cannot half-apply.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SrimRuntimeDefaults".
 */
export interface SrimRuntimeDefaults {
  orchestration: Orchestration;
  execution: Execution;
  gateway: Gateway;
  persistence: PersistenceDefaults;
  audit: Audit;
  ui: RuntimeUi;
}
/**
 * `Persistence` without `table`, which is derived from each Sub-Skill's V.tables.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PersistenceDefaults".
 */
export interface PersistenceDefaults {
  database: string;
  action: string;
}
/**
 * `GET/PUT /admin/srim-defaults`: the tenant's values (ISA14's until it sets its own).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SrimDefaultsView".
 */
export interface SrimDefaultsView {
  defaults: SrimRuntimeDefaults;
  /**
   * true while the tenant has not set its own values
   */
  is_default: boolean;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ObservabilitySignal".
 */
export interface ObservabilitySignal {
  /**
   * Pattern: `^OBS-\d{2,3}$`
   */
  id: string;
  signal: string;
  configuration: string;
  scope: string;
  owner: string;
  updated: string;
  status: "Enabled" | "Off";
}
/**
 * `GET /admin/observability`: the signals, then the token usage rows.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ObservabilityView".
 */
export interface ObservabilityView {
  rows: ObservabilitySignal[];
}
/**
 * One row of the table. `id` is the row's own key (stable across edits), not "License ID".
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LicenseRow".
 */
export interface LicenseRow {
  /**
   * Pattern: `^[A-Za-z0-9_-]{1,64}$`
   */
  id: string;
  license_id?: string;
  plan?: string;
  seats?: string;
  renewal?: string;
  amount?: string;
  billing_contact?: string;
  status?: string;
}
/**
 * `PUT /admin/licenses`: every row, in table order. A row left out is deleted.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Licenses".
 */
export interface Licenses {
  /**
   * @maxItems 200
   */
  rows: LicenseRow[];
}
/**
 * `GET/PUT /admin/licenses`: the tenant's rows (the defaults until it saves its own).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LicensesView".
 */
export interface LicensesView {
  rows: LicenseRow[];
  /**
   * true while the tenant has not saved its own rows
   */
  is_default: boolean;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EvalSuite".
 */
export interface EvalSuite {
  /**
   * Pattern: `^EVAL-\d{2,3}$`
   */
  id: string;
  suite: string;
  dataset: string;
  trigger: string;
  score: string;
  owner: string;
  updated: string;
  status: "Passing" | "Failing" | "Non-certifying" | "Blocked";
}
/**
 * `GET /admin/evals`: one suite per project with test runs, newest run first.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EvalsView".
 */
export interface EvalsView {
  rows: EvalSuite[];
}
/**
 * One model of one slot: the primary (the default) or the fallback.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LlmSlotModel".
 */
export interface LlmSlotModel {
  /**
   * Pattern: `^MDL-\d{2,3}$`
   */
  id: string;
  slot: string;
  use: string;
  model: string;
  provider: string;
  tier: "Premium" | "Standard";
  role: "primary" | "fallback";
  status: "Active" | "Mock";
}
/**
 * `GET /admin/models`: every slot's two models under the current provider mode.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LlmSlotsView".
 */
export interface LlmSlotsView {
  mode: "mock" | "bifrost" | "openai";
  rows: LlmSlotModel[];
}
/**
 * One row of the table. `id` is the row's own key (stable across edits), not "Setting ID".
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SettingRow".
 */
export interface SettingRow {
  /**
   * Pattern: `^[A-Za-z0-9_-]{1,64}$`
   */
  id: string;
  setting_id?: string;
  setting?: string;
  value?: string;
  scope?: string;
  owner?: string;
  updated?: string;
  status?: string;
}
/**
 * `PUT /admin/settings`: every row, in table order. A row left out is deleted.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SystemSettings".
 */
export interface SystemSettings {
  /**
   * @maxItems 200
   */
  rows: SettingRow[];
}
/**
 * `GET/PUT /admin/settings`: the tenant's rows (the defaults until it saves its own).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SystemSettingsView".
 */
export interface SystemSettingsView {
  rows: SettingRow[];
  /**
   * true while the tenant has not saved its own rows
   */
  is_default: boolean;
}
/**
 * Replaces the tenant's policy. `If-Match` carries the row version (0 while no row exists).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EmailPolicyPut".
 */
export interface EmailPolicyPut {
  mode: EmailPolicyMode;
  /**
   * @maxItems 500
   */
  domains?: DomainEntry[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DomainEntry".
 */
export interface DomainEntry {
  domain: string;
  kind: DomainKind;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EmailPolicyView".
 */
export interface EmailPolicyView {
  mode: EmailPolicyMode;
  domains: EmailPolicyDomain[];
  is_default: boolean;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EmailPolicyDomain".
 */
export interface EmailPolicyDomain {
  domain: string;
  kind: DomainKind;
  added_at?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EmailPolicyImpactItem".
 */
export interface EmailPolicyImpactItem {
  kind: string;
  id: string;
  email: string;
  state: string;
}
/**
 * Who the CURRENT policy would no longer admit. Listing only: nothing is revoked or deleted.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EmailPolicyImpact".
 */
export interface EmailPolicyImpact {
  items: EmailPolicyImpactItem[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ManifestVersionList".
 */
export interface ManifestVersionList {
  items: ManifestVersion[];
}
/**
 * One stored manifest: a Sub-Skill build stage key, or a Workflow build.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ManifestVersion".
 */
export interface ManifestVersion {
  version: string;
  sha256: string;
  build_no: number;
  cycle?: number | null;
  attempt?: number | null;
  is_frozen: boolean;
  created_at: string;
}
/**
 * The manifest as stored, rendered read-only by the viewer (never as HTML).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ManifestView".
 */
export interface ManifestView {
  version: string;
  sha256: string;
  build_no: number;
  cycle?: number | null;
  attempt?: number | null;
  is_frozen: boolean;
  created_at: string;
  schema_version: string;
  /**
   * the Sub-Skill was reused, or its hash equals the build before
   */
  reused?: boolean;
  /**
   * E14.3: the certificate this Sub-Skill's certificate was carried over from (the manifest's certification.reused_from); null when it earned its own
   */
  reused_from?: string | null;
  manifest: {
    [k: string]: JsonValue | undefined;
  };
}
/**
 * The README tab: help text. Only its structure is checked, its content is not interpreted.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ReadmeTab".
 */
export interface ReadmeTab {
  /**
   * Pattern: `^BuLLM - Admin Masters \(BAM\)`
   */
  title: string;
  rows:
    | []
    | [string | null]
    | [string | null, string | null]
    | [string | null, string | null, string | null]
    | [string | null, string | null, string | null, string | null][];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "OrganizationPayload".
 */
export interface OrganizationPayload {
  org_name?: string;
  type?: string;
  code?: string;
  location?: string;
  org_details?: string;
  employees?: string;
  customers?: string;
  offerings?: string;
  competencies?: string;
  data_sources?: string;
  systems_tools?: string;
  assets?: string;
  certifications?: string;
  misc_audit?: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RulesPayload".
 */
export interface RulesPayload {
  domain_rule?: string;
  pcb_panelization?: string;
  components_bom?: string;
  materials_finish?: string;
  box_build?: string;
  machine_hr_rates?: string;
  outsourced_services?: string;
  assembly_routing?: string;
  rules_dfm_sourcing?: string;
  misc?: string;
  rag_reference?: RagReference | null;
}
/**
 * RAG Reference cell (Rules and Skills): a JSON object with exactly these 7 keys.
 *
 * Values may be empty strings. `Links / Path` is a pointer and is never fetched.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RagReference".
 */
export interface RagReference {
  Example: string;
  "Links / Path": string;
  "Entity / Node Type": string;
  "Security / Access Level": string;
  "Refresh Frequency": string;
  "ID Field": string;
  "Parent Entity": string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AgentsPayload".
 */
export interface AgentsPayload {
  agent_name?: string;
  description?: string;
  model?: string;
  repo?: string;
  api?: string;
  mcp_server?: string;
  script?: string;
  prompt?: string;
  eval?: string;
  logs?: string;
  misc?: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SkillsPayload".
 */
export interface SkillsPayload {
  skill?: string;
  documents?: string;
  rfq_inquiries?: string;
  currency?: string;
  supplier_master?: string;
  commodity_pricing?: string;
  shipping_logistics?: string;
  templates?: string;
  hitl_governance?: string;
  misc?: string;
  rag_reference?: RagReference | null;
}
/**
 * Tooling master: add-on tool categories and their bindings (Manufacturing Masters v0.2).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ToolingPayload".
 */
export interface ToolingPayload {
  category?: string;
  examples?: string;
  links_path?: string;
  owner_access?: string;
  record_status?: string;
  source_version_checked_at?: string;
  search_tag?: string;
  tenant_account_scope?: string;
  entity_node_type?: string;
  security_access_level?: string;
  refresh_frequency?: string;
  parent_entity?: string;
  source_evidence_ref?: string;
  binding_review_state?: string;
  search_aliases_category?: string;
}
/**
 * One of the 43 frozen filetypes. Changed only by super-admin through a new workbook (O-23).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FiletypePayload".
 */
export interface FiletypePayload {
  file_format: string;
  tier: number;
  purpose: string;
  rag_ingestion: string;
  /**
   * Pattern: `^https?://\S+$`
   */
  example: string;
}
/**
 * The nine SOW sections of TD §10.6, in order.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowDocument".
 */
export interface SowDocument {
  overview: Overview;
  users_authority: UsersAuthority;
  scope: Scope;
  /**
   * @minItems 1
   */
  modules: [Module, ...Module[]];
  /**
   * @minItems 1
   */
  features: [FeatureItem, ...FeatureItem[]];
  data_integrations: DataIntegrations;
  rules_constraints: RulesConstraints;
  deliverables_acceptance: DeliverablesAcceptance;
  assumptions_open_points: AssumptionsOpenPoints;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Overview".
 */
export interface Overview {
  /**
   * @minItems 1
   */
  citations: [Citation | FdeCitation, ...(Citation | FdeCitation)[]];
  client: string;
  objective: string;
  background: string;
  topic: string;
  history?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Citation".
 */
export interface Citation {
  okf_ref_id: string;
  document_version_id: string;
  location: SbamContracts_Sow__Location;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "sbam_contracts__sow__Location".
 */
export interface SbamContracts_Sow__Location {
  page?: number | null;
  line?: number | null;
  sheet?: string | null;
  cell?: string | null;
}
/**
 * A statement the FDE sourced themselves: no `okf_ref_id`, so nothing to look up in the bundle.
 *
 * The API stamps `author` and `date` on save (an editor cannot sign as someone else or backdate).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FdeCitation".
 */
export interface FdeCitation {
  kind: "fde";
  author: string;
  date: string;
  note?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "UsersAuthority".
 */
export interface UsersAuthority {
  /**
   * @minItems 1
   */
  citations: [Citation | FdeCitation, ...(Citation | FdeCitation)[]];
  /**
   * @minItems 1
   */
  roles: [Role, ...Role[]];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Role".
 */
export interface Role {
  role: string;
  decision_rights: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Scope".
 */
export interface Scope {
  /**
   * @minItems 1
   */
  citations: [Citation | FdeCitation, ...(Citation | FdeCitation)[]];
  /**
   * @minItems 1
   */
  in_scope: [string, ...string[]];
  out_of_scope: string[];
}
/**
 * A future Agent (TD: Macro Skill).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Module".
 */
export interface Module {
  /**
   * @minItems 1
   */
  citations: [Citation | FdeCitation, ...(Citation | FdeCitation)[]];
  /**
   * Pattern: `^M-[A-Za-z0-9][A-Za-z0-9.-]*$`
   */
  id: string;
  name: string;
  purpose: string;
  agent_role: string;
}
/**
 * A future Sub-Skill. Fields map onto ISATVON 1.4 I/S/A/T/V/O/N.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FeatureItem".
 */
export interface FeatureItem {
  /**
   * @minItems 1
   */
  citations: [Citation | FdeCitation, ...(Citation | FdeCitation)[]];
  /**
   * Pattern: `^F-[A-Za-z0-9][A-Za-z0-9.-]*$`
   */
  id: string;
  /**
   * Pattern: `^M-[A-Za-z0-9][A-Za-z0-9.-]*$`
   */
  module_id: string;
  name: string;
  trigger: string;
  action: string;
  check: string;
  bound: Bound;
  /**
   * @minItems 1
   */
  inputs_state: [string, ...string[]];
  external_data: string[];
  tools: FeatureTools;
  tables: string[];
  /**
   * @minItems 1
   */
  success_criteria: [string, ...string[]];
  output: string;
  handoff: string;
  notifications: string[];
}
/**
 * Retry policy; becomes the Sub-Skill's max_iterations and escalation.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Bound".
 */
export interface Bound {
  max_attempts: number;
  on_exhaustion: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FeatureTools".
 */
export interface FeatureTools {
  /**
   * @minItems 1
   */
  action: [string, ...string[]];
  /**
   * @minItems 1
   */
  check: [string, ...string[]];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DataIntegrations".
 */
export interface DataIntegrations {
  /**
   * @minItems 1
   */
  citations: [Citation | FdeCitation, ...(Citation | FdeCitation)[]];
  sources: string[];
  apis: string[];
  tables: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RulesConstraints".
 */
export interface RulesConstraints {
  /**
   * @minItems 1
   */
  citations: [Citation | FdeCitation, ...(Citation | FdeCitation)[]];
  rule_refs: string[];
  constraints: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DeliverablesAcceptance".
 */
export interface DeliverablesAcceptance {
  /**
   * @minItems 1
   */
  citations: [Citation | FdeCitation, ...(Citation | FdeCitation)[]];
  /**
   * @minItems 1
   */
  deliverables: [string, ...string[]];
  /**
   * @minItems 1
   */
  acceptance_criteria: [string, ...string[]];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AssumptionsOpenPoints".
 */
export interface AssumptionsOpenPoints {
  /**
   * @minItems 1
   */
  citations: [Citation | FdeCitation, ...(Citation | FdeCitation)[]];
  assumptions: string[];
  open_points: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowOverview".
 */
export interface SowOverview {
  sow_id: string;
  current?: SowVersionSummary | null;
  approved?: SowVersionSummary | null;
  etag: string;
  /**
   * @maxItems 50
   */
  sources_changed?: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowVersionSummary".
 */
export interface SowVersionSummary {
  id: string;
  version: number;
  status: SowVersionStatus;
  source: SowVersionSource;
  sha256?: string | null;
  parent_version?: number | null;
  knowledge_version_id: string;
  error_reason?: string | null;
  author?: string | null;
  created_at: string;
  approved_by?: string | null;
  approved_at?: string | null;
  verification?: SowVerification | null;
}
/**
 * How much of a generated SOW was checked (DF-30). Staged generation rewrites each module's
 * features in a second call; a module whose answer kept failing its checks keeps the first pass's
 * draft features, which nobody checked, and when the merged document fails its final check the
 * first pass's SOW is used as it is. The FDE sees a warning; approval is not blocked.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowVerification".
 */
export interface SowVerification {
  unverified_modules?: string[];
  first_pass_used?: boolean;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowVersionList".
 */
export interface SowVersionList {
  items: SowVersionSummary[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowVersionDetail".
 */
export interface SowVersionDetail {
  id: string;
  version: number;
  status: SowVersionStatus;
  source: SowVersionSource;
  sha256?: string | null;
  parent_version?: number | null;
  knowledge_version_id: string;
  error_reason?: string | null;
  author?: string | null;
  created_at: string;
  approved_by?: string | null;
  approved_at?: string | null;
  verification?: SowVerification | null;
  content_tiptap?: TipTapNode | null;
  structured?: {
    [k: string]: unknown | undefined;
  } | null;
  citations?: SowCitationRef[];
}
/**
 * Any TipTap node. The SOW shape (module docstring) is checked by the server on save.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TipTapNode".
 */
export interface TipTapNode {
  type: string;
  attrs?: {
    [k: string]: unknown | undefined;
  } | null;
  content?: TipTapNode[] | null;
  text?: string | null;
  marks?: TipTapMark[] | null;
  [k: string]: unknown | undefined;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TipTapMark".
 */
export interface TipTapMark {
  type: string;
  attrs?: {
    [k: string]: unknown | undefined;
  } | null;
  [k: string]: unknown | undefined;
}
/**
 * A citation with where it sits in the document (`features.0`, `scope`, ...).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowCitationRef".
 */
export interface SowCitationRef {
  path: string;
  kind?: "okf" | "fde";
  okf_ref_id?: string | null;
  document_version_id?: string | null;
  location?: {
    [k: string]: unknown | undefined;
  };
  author?: string | null;
  date?: string | null;
  note?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowSaveRequest".
 */
export interface SowSaveRequest {
  content_tiptap: TipTapNode;
  base_version: number;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowDiff".
 */
export interface SowDiff {
  version: number;
  other: number;
  sections: SowSectionDiff[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowSectionDiff".
 */
export interface SowSectionDiff {
  section_id:
    | "overview"
    | "users_authority"
    | "scope"
    | "modules"
    | "features"
    | "data_integrations"
    | "rules_constraints"
    | "deliverables_acceptance"
    | "assumptions_open_points";
  change: SectionChange;
  items?: SowDiffItem[];
}
/**
 * A changed module / feature (by id) or, in other sections, a changed field (by name).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowDiffItem".
 */
export interface SowDiffItem {
  id: string;
  change: SectionChange;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowRegenerateRequest".
 */
export interface SowRegenerateRequest {
  hint?: string | null;
  answers?:
    | []
    | [ClarifyAnswer]
    | [ClarifyAnswer, ClarifyAnswer]
    | [ClarifyAnswer, ClarifyAnswer, ClarifyAnswer]
    | [ClarifyAnswer, ClarifyAnswer, ClarifyAnswer, ClarifyAnswer]
    | [ClarifyAnswer, ClarifyAnswer, ClarifyAnswer, ClarifyAnswer, ClarifyAnswer]
    | [ClarifyAnswer, ClarifyAnswer, ClarifyAnswer, ClarifyAnswer, ClarifyAnswer, ClarifyAnswer]
    | [ClarifyAnswer, ClarifyAnswer, ClarifyAnswer, ClarifyAnswer, ClarifyAnswer, ClarifyAnswer, ClarifyAnswer]
    | [
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer
      ]
    | [
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer
      ]
    | [
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer
      ]
    | [
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer
      ]
    | [
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer,
        ClarifyAnswer
      ]
    | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ClarifyAnswer".
 */
export interface ClarifyAnswer {
  id: string;
  question: string;
  answer: string;
}
/**
 * POST P/sow/versions/{v}/approve (E7.1): the hash of the version the FDE reviewed.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowApproveRequest".
 */
export interface SowApproveRequest {
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  sha256: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowApproval".
 */
export interface SowApproval {
  version: number;
  status: SowVersionStatus;
  is_locked: boolean;
  approved_at: string;
  approved_by: string;
  sha256: string;
}
/**
 * What a citation points at (E6.5 citation panel), read from the version's OKF bundle.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowCitationDetail".
 */
export interface SowCitationDetail {
  okf_ref_id: string;
  kind: "chunk" | "entity";
  document_version_id: string;
  title?: string | null;
  location: {
    [k: string]: unknown | undefined;
  };
  passage: string;
  truncated?: boolean;
  source_available: boolean;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CodeAttemptList".
 */
export interface CodeAttemptList {
  items: CodeAttemptSummary[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CodeAttemptSummary".
 */
export interface CodeAttemptSummary {
  build_no: number;
  cycle: number;
  attempt: number;
  status: string;
  template_name: string;
  template_version: string;
  correction_reason?: string | null;
  files: CodeFileRef[];
  findings: CodeFinding[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CodeFileRef".
 */
export interface CodeFileRef {
  path: string;
  sha256: string;
}
/**
 * One gate finding (the shape E11.3 / E12.2 write into `code_attempts.findings`).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CodeFinding".
 */
export interface CodeFinding {
  gate: string;
  code: string;
  file?: string | null;
  line?: number | null;
  col?: number | null;
  message: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CodeFileView".
 */
export interface CodeFileView {
  path: string;
  sha256: string;
  content: string;
  truncated: boolean;
  slots: LineRange[];
  findings: CodeFinding[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LineRange".
 */
export interface LineRange {
  start: number;
  end: number;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CodeDiff".
 */
export interface CodeDiff {
  from_attempt: number;
  to_attempt: number;
  path: string;
  changed: boolean;
  unified: string;
  truncated: boolean;
}
/**
 * GET W/code: the Workflow's code as stored: a group per Sub-Skill, plus the Workflow's own.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowCodeTree".
 */
export interface WorkflowCodeTree {
  workflow_id: string;
  groups: WorkflowCodeGroup[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowCodeGroup".
 */
export interface WorkflowCodeGroup {
  kind: GroupKind;
  group_id: string;
  label: string;
  build_no?: number | null;
  cycle?: number | null;
  attempt?: number | null;
  status?: string | null;
  files: WorkflowCodeFile[];
  gates: GateStatusRow[];
  findings: CodeFinding[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowCodeFile".
 */
export interface WorkflowCodeFile {
  path: string;
  sha256: string;
  tag: FileTag;
  findings: CodeFinding[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GateStatusRow".
 */
export interface GateStatusRow {
  gate: string;
  status: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowFileView".
 */
export interface WorkflowFileView {
  group_id: string;
  path: string;
  tag: FileTag;
  sha256: string;
  content: string;
  truncated: boolean;
  findings: CodeFinding[];
}
/**
 * `POST P/sow/new-version` (E7.2): start a scope change from the approved version. The
 * answer is the new IN_REVIEW draft (`SowVersionSummary`), a copy of the approved content.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowNewVersionRequest".
 */
export interface SowNewVersionRequest {
  reason: string;
}
/**
 * `POST P/sow/revert`: drop the open draft and go back to the approved version. The draft
 * becomes SUPERSEDED (it stays in the history), the project returns to WORKFLOW_CREATED and the
 * current version is the approved one again. The answer is the approved `SowVersionSummary`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowRevertRequest".
 */
export interface SowRevertRequest {
  reason?: string | null;
}
/**
 * `GET P/sow/versions/{v}/impact` (E7.2): what approving draft `version` would invalidate in
 * the Workflow of the approved `base_version`. Computed on the server only; the same function
 * runs at approval and its result is stored (`sow_impacts`), so the preview is what happens.
 * Sub-Skills not listed keep their state (`reused_sub_skills_count`). `added_modules` will get
 * new Macro Skills.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowImpact".
 */
export interface SowImpact {
  version: number;
  base_version: number;
  changed_sections: SowSectionDiff[];
  affected_macro_skills: SowImpactMacroSkill[];
  affected_sub_skills: SowImpactSubSkill[];
  added_modules: string[];
  reused_sub_skills_count: number;
}
/**
 * A Macro Skill of the current Workflow whose SOW sections changed.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowImpactMacroSkill".
 */
export interface SowImpactMacroSkill {
  macro_category: string;
  reason: string;
}
/**
 * A Sub-Skill that cites a changed or removed feature: it is invalidated and rebuilt.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SowImpactSubSkill".
 */
export interface SowImpactSubSkill {
  skill_id: string;
  reason: string;
}
/**
 * `202 Accepted` body of every long-running command.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RunAccepted".
 */
export interface RunAccepted {
  run: Run;
}
/**
 * `runtime_registry.json` as the generator writes it and the sync loads it.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RuntimeRegistry".
 */
export interface RuntimeRegistry {
  image_digest?: string | null;
  /**
   * Pattern: `^\d+\.\d+\.\d+$`
   */
  python_version: string;
  /**
   * @minItems 1
   */
  packages: [RuntimePackage, ...RuntimePackage[]];
  generated_at: string;
  /**
   * Pattern: `^sha256:[0-9a-f]{64}$`
   */
  content_sha256: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RuntimePackage".
 */
export interface RuntimePackage {
  /**
   * Pattern: `^[a-z0-9]+(-[a-z0-9]+)*$`
   */
  name: string;
  version: string;
  /**
   * Items: Pattern: `^[A-Za-z_][A-Za-z0-9_]*$`
   */
  top_level_modules: string[];
  allowed: boolean;
}
/**
 * Every state enum in one model, so the generated TypeScript exports them as string unions.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StateMachineStates".
 */
export interface StateMachineStates {
  actor: Actor;
  machine: MachineName;
  project_pipeline: ProjectPipelineState;
  workflow: WorkflowState;
  document_version: DocumentVersionState;
  sow_version: SowVersionState;
  sub_skill: SubSkillState;
  agent: AgentState;
  knowledge_version: KnowledgeVersionState;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Tenant".
 */
export interface Tenant {
  id: string;
  name: string;
  keycloak_org_id: string | null;
  status: TenantStatus;
  created_at: string;
}
/**
 * GET /me. `user` and `tenant` are null for a platform super-admin, who has no tenant.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Me".
 */
export interface Me {
  user: UserProfile | null;
  tenant: Tenant | null;
  roles: string[];
  assigned_projects: string[];
}
/**
 * The caller's row in the users mirror, refreshed from the token on login.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "UserProfile".
 */
export interface UserProfile {
  id: string;
  keycloak_sub: string;
  tenant_id: string;
  email: string | null;
  display_name: string | null;
  portal_roles: string[];
  last_login_at: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "UserInvite".
 */
export interface UserInvite {
  email: string;
  roles: ("sbam-admin" | "sbam-fde")[];
}
/**
 * Partial update: `roles` replaces the user's portal roles; `active=false` deactivates.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "UserPatch".
 */
export interface UserPatch {
  roles?: ("sbam-admin" | "sbam-fde")[] | null;
  active?: boolean | null;
}
/**
 * A user of the caller's tenant, as the admin sees it. The ETag header carries row_version.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TenantUser".
 */
export interface TenantUser {
  id: string;
  email: string | null;
  display_name: string | null;
  portal_roles: string[];
  status: UserStatus;
  last_login_at: string | null;
  created_at: string;
  row_version: number;
}
/**
 * An invitation as the admin sees it. The ETag header carries `row_version`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Invitation".
 */
export interface Invitation {
  id: string;
  email: string;
  roles: string[];
  state: InvitationState;
  created_at: string;
  expires_at: string;
  last_sent_at: string | null;
  resend_count: number;
  accepted_at: string | null;
  row_version: number;
}
/**
 * `POST .../invitations`: invite `email` into the caller's tenant with `roles`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "InvitationCreate".
 */
export interface InvitationCreate {
  email: string;
  roles: ("sbam-admin" | "sbam-fde")[];
}
/**
 * `POST .../invitations/accept`: the raw token from the email link. Write-only — the only model
 * here that carries a token, and it never appears in a response.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "InvitationAccept".
 */
export interface InvitationAccept {
  /**
   * Pattern: `^[A-Za-z0-9_-]{32,128}$`
   */
  token: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "InvitationList".
 */
export interface InvitationList {
  /**
   * @maxItems 500
   */
  invitations?: Invitation[];
}
/**
 * What `accept` answers: the final state and where to continue for credential setup. Keycloak
 * owns the password/MFA step; `continue_url` is that location, or null when the client decides.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "InvitationAccepted".
 */
export interface InvitationAccepted {
  state: InvitationState;
  continue_url?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Project".
 */
export interface Project {
  id: string;
  tenant_id: string;
  name: string;
  client_name: string | null;
  description: string | null;
  context_notes: string | null;
  allow_restricted?: boolean;
  domain_tags?: string[];
  goal?: string | null;
  status: ProjectStatus;
  pipeline_state: ProjectPipelineState;
  row_version: number;
  created_at: string;
  updated_at: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProjectCreate".
 */
export interface ProjectCreate {
  /**
   * Pattern: `^[^\x00-\x1f\x7f-\x9f]*$`
   */
  name: string;
  client_name?: string | null;
  description?: string | null;
  context_notes?: string | null;
  /**
   * @maxItems 20
   *
   * Items: Pattern: `^[^\x00-\x1f\x7f-\x9f]*$`
   */
  domain_tags?:
    | []
    | [string]
    | [string, string]
    | [string, string, string]
    | [string, string, string, string]
    | [string, string, string, string, string]
    | [string, string, string, string, string, string]
    | [string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string, string, string]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ];
}
/**
 * Partial update: only the fields sent change. `null` clears an optional field.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProjectPatch".
 */
export interface ProjectPatch {
  name?: string | null;
  client_name?: string | null;
  description?: string | null;
  context_notes?: string | null;
  allow_restricted?: boolean | null;
  domain_tags?:
    | []
    | [string]
    | [string, string]
    | [string, string, string]
    | [string, string, string, string]
    | [string, string, string, string, string]
    | [string, string, string, string, string, string]
    | [string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string, string, string]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | null;
}
/**
 * `PUT /projects/{id}/goal` with `If-Match` (#720): the new goal; `null` clears it.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProjectGoalPut".
 */
export interface ProjectGoalPut {
  goal: string | null;
}
/**
 * `GET` / `PUT /projects/{id}/goal`: the project's goal (None before one is set) and the
 * ISATVON template shown under it (#798; empty while no goal is set). The ETag header is the
 * project's `row_version`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProjectGoalOut".
 */
export interface ProjectGoalOut {
  project_id: string;
  goal: string | null;
  isatvon?: GoalIsatvonSection[];
}
/**
 * One row of the ISATVON template shown under the FDE's goal (#798).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GoalIsatvonSection".
 */
export interface GoalIsatvonSection {
  key: IsatvonKey;
  label: string;
  text: string;
}
/**
 * `PUT /projects/{id}/assistant-thread` with `If-Match`: the whole thread, oldest first. An
 * empty list clears it.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AssistantThreadPut".
 */
export interface AssistantThreadPut {
  /**
   * @maxItems 500
   */
  messages: AssistantMessage[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AssistantMessage".
 */
export interface AssistantMessage {
  /**
   * Pattern: `^[A-Za-z0-9_-]{1,64}$`
   */
  id: string;
  role: AssistantRole;
  /**
   * Pattern: `^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]*$`
   */
  text: string;
  created_at?: string | null;
}
/**
 * `GET` / `PUT /projects/{id}/assistant-thread`: the caller's own thread for the project
 * (empty before the first save). The ETag is the thread's version, `"0"` before the first save.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AssistantThread".
 */
export interface AssistantThread {
  project_id: string;
  messages: AssistantMessage[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProjectMembersPut".
 */
export interface ProjectMembersPut {
  /**
   * @maxItems 50
   */
  user_ids: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProjectMembers".
 */
export interface ProjectMembers {
  project_id: string;
  members: TenantUser[];
}
/**
 * `GET /projects/{id}/pipeline`: the dashboard's pipeline panel.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PipelineTimeline".
 */
export interface PipelineTimeline {
  state: ProjectPipelineState;
  steps: PipelineStep[];
  counts: PipelineCounts;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PipelineStep".
 */
export interface PipelineStep {
  name: ProjectPipelineState;
  status: PipelineStepStatus;
  started_at: string | null;
  ended_at: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PipelineCounts".
 */
export interface PipelineCounts {
  uploaded: number;
  parsed: number;
  rejected: number;
  failed: number;
}
/**
 * One Workflow SBAM created for an approved SOW version (read-only but for its name).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowSummary".
 */
export interface WorkflowSummary {
  id: string;
  project_id: string;
  sow_version_id: string;
  name: string;
  /**
   * Pattern: `^[1-9][0-9]*\.0\.[0-9]+$`
   */
  version: string;
  state: WorkflowState;
  created_by: string;
  created_at: string;
  row_version: number;
}
/**
 * PATCH W (E8.1): the name is the only thing a person may change on a Workflow.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowRename".
 */
export interface WorkflowRename {
  /**
   * Pattern: `^[^\x00-\x1f\x7f-\x9f]*$`
   */
  name: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "UploadRequest".
 */
export interface UploadRequest {
  /**
   * @minItems 1
   * @maxItems 20
   */
  files:
    | [UploadFile]
    | [UploadFile, UploadFile]
    | [UploadFile, UploadFile, UploadFile]
    | [UploadFile, UploadFile, UploadFile, UploadFile]
    | [UploadFile, UploadFile, UploadFile, UploadFile, UploadFile]
    | [UploadFile, UploadFile, UploadFile, UploadFile, UploadFile, UploadFile]
    | [UploadFile, UploadFile, UploadFile, UploadFile, UploadFile, UploadFile, UploadFile]
    | [UploadFile, UploadFile, UploadFile, UploadFile, UploadFile, UploadFile, UploadFile, UploadFile]
    | [UploadFile, UploadFile, UploadFile, UploadFile, UploadFile, UploadFile, UploadFile, UploadFile, UploadFile]
    | [
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile
      ]
    | [
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile
      ]
    | [
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile
      ]
    | [
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile
      ]
    | [
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile
      ]
    | [
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile
      ]
    | [
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile
      ]
    | [
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile
      ]
    | [
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile
      ]
    | [
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile
      ]
    | [
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile,
        UploadFile
      ];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "UploadFile".
 */
export interface UploadFile {
  /**
   * Pattern: `^[^/\\\x00-\x1f\x7f-\x9f]+$`
   */
  name: string;
  size: number;
  mime: string;
  path?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "UploadToken".
 */
export interface UploadToken {
  token: string;
  tus_endpoint: string;
  expires_at: string;
  accepted: AcceptedFile[];
  rejected: RejectedFile[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AcceptedFile".
 */
export interface AcceptedFile {
  name: string;
  size: number;
  mime: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RejectedFile".
 */
export interface RejectedFile {
  name: string;
  code: ErrorCode;
}
/**
 * Result of the `scan_clamav` activity: the verdict and the signature set that gave it.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ScanOutcome".
 */
export interface ScanOutcome {
  document_version_id: string;
  verdict: ScanStatus;
  signature_version?: string | null;
}
/**
 * `doc.json`: what a loader read from a document version.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ParsedDocument".
 */
export interface ParsedDocument {
  schema_version?: number;
  document_version_id: string;
  loader: string;
  blocks?: Block[];
  tables?: Table[];
}
/**
 * One piece of the document with where it came from.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Block".
 */
export interface Block {
  type: BlockType;
  text: string;
  level?: number | null;
  page?: number | null;
  sheet?: string | null;
  cell?: string | null;
  line?: number | null;
  table?: number | null;
  ocr?: "llm" | null;
  unreadable?: boolean;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Table".
 */
export interface Table {
  header?: string[];
  rows?: string[][];
  page?: number | null;
  sheet?: string | null;
  range?: string | null;
  start_line?: number | null;
}
/**
 * Kept on the document version (`parse_report`) after every parse attempt.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ParseReport".
 */
export interface ParseReport {
  pages?: number;
  sheets?: number;
  tables?: number;
  warnings?: string[];
  ocr_needed_pages?: number[];
  ocr_pages?: number[];
  unreadable_pages?: number[];
  attachments?: AttachmentReport[];
  archive?: ArchiveReport | null;
}
/**
 * One attachment of a parsed e-mail, in `ParseReport.attachments` of the parent.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AttachmentReport".
 */
export interface AttachmentReport {
  name: string;
  content_type: string;
  size: number;
  outcome: AttachmentOutcome;
  document_id?: string | null;
}
/**
 * What became of the members of a `.zip` or `.tar.gz`, in `ParseReport.archive` (E4.7). Each
 * accepted member is a child document (`DocumentOut.archive_path` is its path in the archive).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ArchiveReport".
 */
export interface ArchiveReport {
  members_total?: number;
  accepted?: number;
  rejected?: RejectedMember[];
}
/**
 * An archive member that was not taken, and why: `PATH_UNSAFE`, `NESTED_ARCHIVE`, `ENCRYPTED`,
 * `UNSUPPORTED_TYPE`, `ARCHIVE_LIMIT` or `FILE_LIMIT_REACHED`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RejectedMember".
 */
export interface RejectedMember {
  path: string;
  code: ErrorCode;
}
/**
 * Result of the `parse_document` activity. `code` is set when the version is PARSE_FAILED.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ParseOutcome".
 */
export interface ParseOutcome {
  document_version_id: string;
  parsed: boolean;
  code?: ErrorCode | null;
  report?: ParseReport | null;
}
/**
 * What the vision model answers for one page (`sbam-ocr`). Nothing else is accepted: a model
 * that adds a field (`status`, `approved`, ...) is re-asked and the answer is never stored.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "OcrPage".
 */
export interface OcrPage {
  page: number;
  markdown: string;
  unreadable?: boolean;
}
/**
 * What the model answers when asked how useful one parsed document is for the project's goal
 * (#802). Nothing else is accepted: a model that adds a field is re-asked, never stored. `score`
 * only orders documents within a level; the level and the reason are what the FDE reads.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RelevanceAnswer".
 */
export interface RelevanceAnswer {
  level: RelevanceLevel;
  score: number;
  reason: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterEntryCreate".
 */
export interface MasterEntryCreate {
  payload: {
    [k: string]: unknown | undefined;
  };
  row_label?: string | null;
  project_id?: string | null;
}
/**
 * The full new payload. The entry's ETag goes in `If-Match`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterVersionCreate".
 */
export interface MasterVersionCreate {
  payload: {
    [k: string]: unknown | undefined;
  };
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterEntry".
 */
export interface MasterEntry {
  id: string;
  tenant_id: string;
  project_id: string | null;
  master_type: MasterType;
  stable_id: string;
  row_label: string;
  status: MasterStatus;
  source_kind: SourceKind;
  version: number;
  payload: {
    [k: string]: unknown | undefined;
  };
  created_at: string;
  updated_at: string;
}
/**
 * GET /admin/filetypes (E3.7): a frozen Filetype row plus SBAM's loader configuration.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "FiletypeInfo".
 */
export interface FiletypeInfo {
  row_label: string;
  file_format: string;
  tier: number;
  purpose: string;
  rag_ingestion: string;
  example: string;
  mvp_enabled: boolean;
  loader: string | null;
  extensions: string[];
  intent_class: string;
  default_route: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MastersSnapshot".
 */
export interface MastersSnapshot {
  id: string;
  tenant_id: string;
  project_id: string;
  entries: SnapshotEntry[];
  documents?: SnapshotDocument[];
  /**
   * Pattern: `^sha256:[0-9a-f]{64}$`
   */
  sha256: string;
  created_at: string;
}
/**
 * One pinned entry. The snapshot pins every live entry of the project; whoever uses it decides
 * inclusion from `status` and `restricted` (E3.6: ILLUSTRATIVE / RETIRED never, Restricted only
 * when the project allows it).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SnapshotEntry".
 */
export interface SnapshotEntry {
  entry_id: string;
  master_type: MasterType;
  stable_id: string;
  version: number;
  status: MasterStatus;
  restricted?: boolean;
}
/**
 * One parsed master document pinned by a snapshot (E3.8b): the file's content hash and the key
 * of its `doc.md`, so a build reads exactly what was pinned. The Admin attached it as context for
 * one master; it never counts as an FDE source (C3).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SnapshotDocument".
 */
export interface SnapshotDocument {
  document_id: string;
  title: string;
  master_type: MasterType;
  intent_class: string;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  sha256: string;
  derived_md_key: string;
}
/**
 * What went into masters.jsonl and what didn't; included + excluded = snapshot size.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "InclusionReport".
 */
export interface InclusionReport {
  snapshot_id: string;
  dataset: string;
  storage_key: string;
  sha256: string;
  included: string[];
  excluded: ExcludedEntry[];
  refresh_due: string[];
  warnings: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ExcludedEntry".
 */
export interface ExcludedEntry {
  stable_id: string;
  master_type: MasterType;
  reason: "RESTRICTED" | "ILLUSTRATIVE" | "RETIRED" | "DRAFT_RULE";
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ImportReport".
 */
export interface ImportReport {
  mode: ImportMode;
  applied: boolean;
  /**
   * Pattern: `^sha256:[0-9a-f]{64}$`
   */
  sha256: string;
  tabs: ImportTabReport[];
  stable_ids: string[];
  statuses: {
    [k: string]: number | undefined;
  };
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ImportTabReport".
 */
export interface ImportTabReport {
  name: string;
  created?: number;
  updated?: number;
  unchanged?: number;
  missing?: number;
  errors?: ImportRowError[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ImportRowError".
 */
export interface ImportRowError {
  tab: string;
  row?: number | null;
  column?: string | null;
  message: string;
}
/**
 * `GET /admin/master-types` (TD §8.3): the frozen BAM 0.2 layout the masters screen is built
 * from, read from the workbook template, plus the README tab.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterTypes".
 */
export interface MasterTypes {
  types: MasterTypeInfo[];
  readme: ReadmeTab;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterTypeInfo".
 */
export interface MasterTypeInfo {
  master_type: MasterType;
  tab: string;
  editable: boolean;
  row_label_prefix: string;
  columns: MasterColumn[];
  payload_schema: {
    [k: string]: unknown | undefined;
  };
}
/**
 * One frozen workbook column: row-2 header, payload field and row-3 description (tooltip).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterColumn".
 */
export interface MasterColumn {
  header: string;
  field: string;
  description: string;
}
/**
 * The optional fields of the multipart POST, next to the `file` part.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterDocumentUpload".
 */
export interface MasterDocumentUpload {
  project_id?: string | null;
  master_type?: ("ORGANIZATION" | "RULES" | "AGENTS" | "SKILLS") | null;
}
/**
 * Confirm or override the route. `master_entry_id` must be an entry of `master_type`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterDocumentPatch".
 */
export interface MasterDocumentPatch {
  master_type: "ORGANIZATION" | "RULES" | "AGENTS" | "SKILLS";
  master_entry_id?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterDocumentOut".
 */
export interface MasterDocumentOut {
  id: string;
  project_id?: string | null;
  title: string;
  filetype_row_label: string;
  intent_class: string;
  master_type: "ORGANIZATION" | "RULES" | "AGENTS" | "SKILLS";
  master_entry_id?: string | null;
  route_source: RouteSource;
  sha256: string;
  size: number;
  scan_status?: ScanStatus | null;
  parse_status: ParseStatus;
  parse_code?: ErrorCode | null;
  created_at: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterDocumentList".
 */
export interface MasterDocumentList {
  items: MasterDocumentOut[];
}
/**
 * `200` body of `POST /admin/masters/parse`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterFileParseResult".
 */
export interface MasterFileParseResult {
  file_name: string;
  file_format: "xlsx" | "csv" | "json";
  sheets: ParsedSheet[];
  warnings?: string[];
}
/**
 * One sheet (an .xlsx tab, the CSV, or one JSON array): the first non-empty row is the
 * header; `rows` maps each header to the cell text.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ParsedSheet".
 */
export interface ParsedSheet {
  name: string;
  headers: string[];
  /**
   * @maxItems 5000
   */
  rows: {
    [k: string]: string | undefined;
  }[];
  /**
   * Data rows in the sheet, not only `rows`
   */
  row_count: number;
  /**
   * `row_count` is more than `rows`: the sheet was not sent in full
   */
  truncated?: boolean;
}
/**
 * `202 Accepted` body of the two masters upload routes when the client asked to respond
 * asynchronously. Poll `GET /admin/masters/scans/{scan_id}`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MastersImportAccepted".
 */
export interface MastersImportAccepted {
  scan_id: string;
  kind: MastersScanKind;
  state: MastersScanState;
  run: Run;
}
/**
 * The state of one scan, and its result once DONE (exactly one of `import_report` /
 * `document` for the kind) or its problem once FAILED.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MastersScanStatus".
 */
export interface MastersScanStatus {
  scan_id: string;
  kind: MastersScanKind;
  state: MastersScanState;
  run?: Run | null;
  import_report?: ImportReport | null;
  document?: MasterDocumentOut | null;
  created?: boolean | null;
  error?: ProblemDetail | null;
  created_at: string;
  updated_at: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "OrganizationPayloadV03".
 */
export interface OrganizationPayloadV03 {
  org_id?: string;
  company_type?: string;
  brand_properties?: string;
  location?: string;
  certifications?: string;
  segment_offerings?: string;
  customers_audience?: string;
  employees_roles?: string;
  data_sources?: string;
  systems_tools?: string;
  assets?: string;
  fde_notes?: string;
  documents?: string;
  artifacts?: string;
  legacy_0_2?: {
    [k: string]: string | undefined;
  } | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RulesPayloadV03".
 */
export interface RulesPayloadV03 {
  rule_id?: string;
  rule_type_description?: string;
  source_evidence?: string;
  mapping_enforcement?: string;
  stop_review_condition?: string;
  owner_version?: string;
  record_status?: string;
  effective_expiry?: string;
  skill_ref?: string;
  tags?: string;
  applies_to?: string;
  fde_use?: string;
  client_use?: string;
  acts_on?: string;
  prompts?: RulePrompts;
  intent?: string;
  /**
   * @maxItems 20
   */
  condition?:
    | []
    | [ConditionRow]
    | [ConditionRow, ConditionRow]
    | [ConditionRow, ConditionRow, ConditionRow]
    | [ConditionRow, ConditionRow, ConditionRow, ConditionRow]
    | [ConditionRow, ConditionRow, ConditionRow, ConditionRow, ConditionRow]
    | [ConditionRow, ConditionRow, ConditionRow, ConditionRow, ConditionRow, ConditionRow]
    | [ConditionRow, ConditionRow, ConditionRow, ConditionRow, ConditionRow, ConditionRow, ConditionRow]
    | [ConditionRow, ConditionRow, ConditionRow, ConditionRow, ConditionRow, ConditionRow, ConditionRow, ConditionRow]
    | [
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow
      ]
    | [
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow
      ]
    | [
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow
      ]
    | [
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow
      ]
    | [
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow
      ]
    | [
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow
      ]
    | [
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow
      ]
    | [
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow
      ]
    | [
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow
      ]
    | [
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow
      ]
    | [
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow
      ]
    | [
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow,
        ConditionRow
      ];
  action?: string;
  source_link?: string;
  /**
   * Pattern: `^(\d{4}-\d{2}-\d{2})?$`
   */
  review_date?: string;
  family?: RuleFamily | "";
  category?: string;
  retired_reason?: string;
  legacy_0_2?: {
    [k: string]: string | undefined;
  } | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RulePrompts".
 */
export interface RulePrompts {
  system?: string;
  /**
   * @maxItems 50
   */
  micro?: MicroPrompt[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MicroPrompt".
 */
export interface MicroPrompt {
  name?: string;
  text?: string;
}
/**
 * One `IF/AND/OR field op value` row of a rule's structured condition.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ConditionRow".
 */
export interface ConditionRow {
  join?: ConditionJoin;
  field?: string;
  op?: ConditionOp;
  value?: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AgentsPayloadV03".
 */
export interface AgentsPayloadV03 {
  agent_id?: string;
  agent_name?: string;
  kind?: AgentKind;
  type?: string;
  reference?: string;
  source?: string;
  tools?: string;
  model?: string;
  tags?: string;
  legacy_0_2?: {
    [k: string]: string | undefined;
  } | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SkillsPayloadV03".
 */
export interface SkillsPayloadV03 {
  skill_id?: string;
  skill?: string;
  instruction?: string;
  source_data?: string;
  automation?: string;
  tech_stack?: string;
  variables?: string;
  outcome?: string;
  next?: string;
  references?: string;
  tags?: string;
  legacy_0_2?: {
    [k: string]: string | undefined;
  } | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ToolingPayloadV03".
 */
export interface ToolingPayloadV03 {
  tooling_id?: string;
  tool_name?: string;
  category?: string;
  links_path?: string;
  owner_access?: string;
  record_status?: string;
  source_version_checked_at?: string;
  refresh_frequency?: string;
  record_type?: string;
  source_tab?: string;
  bullm_badge?: string;
  tags?: string;
  legacy_0_2?: {
    [k: string]: string | undefined;
  } | null;
}
/**
 * A whole template list (`PUT /admin/master-lists/{key}` replaces it, #782).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterList".
 */
export interface MasterList {
  /**
   * @minItems 1
   * @maxItems 64
   *
   * Items: Pattern: `\S`
   */
  headers: [string, ...string[]];
  /**
   * @maxItems 20000
   */
  rows?: string[][];
}
/**
 * Rows the client already mapped onto one master's columns (`POST .../bulk`, #782).
 *
 * `validate-only` writes nothing. `upsert` adds new rows; an exact repeat is skipped and a row
 * whose id exists with different values is reported, never overwritten.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterBulkRequest".
 */
export interface MasterBulkRequest {
  mode: "validate-only" | "upsert";
  /**
   * @minItems 1
   * @maxItems 5000
   */
  rows: [
    {
      [k: string]: string | undefined;
    },
    ...{
      [k: string]: string | undefined;
    }[]
  ];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterBulkReport".
 */
export interface MasterBulkReport {
  master_type: MasterType;
  mode: "validate-only" | "upsert";
  applied: boolean;
  created: string[];
  skipped_exact: number;
  conflicts: BulkConflict[];
  errors: BulkRowError[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BulkConflict".
 */
export interface BulkConflict {
  row: number;
  stable_id: string;
  fields: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BulkRowError".
 */
export interface BulkRowError {
  row: number;
  field?: string | null;
  code: string;
  message: string;
}
/**
 * `POST /admin/masters/samples` (#1355): one bulk report per master of the BuLLM samples.
 *
 * Rows whose id already exists are skipped (or reported as conflicts), never overwritten, so a
 * second load writes nothing.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterSamplesReport".
 */
export interface MasterSamplesReport {
  reports: MasterBulkReport[];
}
/**
 * `POST /admin/rules/{id}/reject`: a rejected rule is Retired with this reason.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RuleRejectRequest".
 */
export interface RuleRejectRequest {
  /**
   * Pattern: `\S`
   */
  reason: string;
}
/**
 * `POST /admin/rules/{id}/merge`: the draft is retired as merged into `into`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RuleMergeRequest".
 */
export interface RuleMergeRequest {
  /**
   * Pattern: `\S`
   */
  into: string;
}
/**
 * `POST /admin/rules/duplicates/dismiss`: keep both rules of a near-duplicate pair.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DuplicateDismissRequest".
 */
export interface DuplicateDismissRequest {
  /**
   * Pattern: `\S`
   */
  a: string;
  /**
   * Pattern: `\S`
   */
  b: string;
}
/**
 * A rule as the Rules workspace lists it (derived fields computed by the server).
 *
 * `entry_id` and `version` address the master entry (approve/reject, If-Match via its GET).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RuleSummary".
 */
export interface RuleSummary {
  entry_id: string;
  project_id?: string | null;
  version: number;
  stable_id: string;
  name: string;
  lifecycle: RuleLifecycle;
  family: RuleFamily;
  category: string;
  owner?: string;
  version_label?: string;
  used_by?: string[];
  review_state?: ReviewState;
  review_days?: number | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RuleHistory".
 */
export interface RuleHistory {
  stable_id: string;
  entries: RuleHistoryEntry[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RuleHistoryEntry".
 */
export interface RuleHistoryEntry {
  version: number;
  at: string;
  by?: string;
  lifecycle: RuleLifecycle;
  note?: string;
}
/**
 * `GET /admin/rules/review`: the drafts waiting for a decision, oldest first.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RuleReview".
 */
export interface RuleReview {
  items: ReviewItem[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ReviewItem".
 */
export interface ReviewItem {
  rule: RuleSummary;
  duplicates?: DuplicateCandidate[];
  has_source: boolean;
  has_review_date: boolean;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DuplicateCandidate".
 */
export interface DuplicateCandidate {
  stable_id: string;
  name: string;
  similarity: number;
}
/**
 * `GET /admin/rules/hygiene`: the four Hygiene lists, plus references to nothing.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RuleHygiene".
 */
export interface RuleHygiene {
  due_for_review: RuleSummary[];
  duplicates: DuplicatePair[];
  never_used: RuleSummary[];
  no_source_or_owner: RuleSummary[];
  dangling?: DanglingRef[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DuplicatePair".
 */
export interface DuplicatePair {
  a: string;
  b: string;
  similarity: number;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DanglingRef".
 */
export interface DanglingRef {
  stable_id: string;
  kind: "skill" | "organization";
  ref: string;
}
/**
 * `GET /admin/rules/counts`: the nav badge and the status chips.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RuleCounts".
 */
export interface RuleCounts {
  draft: number;
  active: number;
  retired: number;
  hygiene_issues: number;
}
/**
 * Roles x capabilities, one cell each: yes / limited / no. Overrides never bypass hard
 * blocks such as the PII detector.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RbacMatrix".
 */
export interface RbacMatrix {
  /**
   * @minItems 8
   * @maxItems 8
   */
  cells: [
    [
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell
    ],
    [
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell
    ],
    [
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell
    ],
    [
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell
    ],
    [
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell
    ],
    [
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell
    ],
    [
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell
    ],
    [
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell,
      RbacCell
    ]
  ];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Guardrails".
 */
export interface Guardrails {
  /**
   * @maxItems 500
   */
  items: Guardrail[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Guardrail".
 */
export interface Guardrail {
  id: string;
  name: string;
  priority: number;
  status?: string;
  type: GuardrailType;
  action: GuardrailAction;
  keywords?: string;
}
/**
 * Editable keyword lists per Guardrails chip (`GUARDRAIL_LIST_NAMES`).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GuardrailLists".
 */
export interface GuardrailLists {
  lists?: {
    /**
     * @maxItems 5000
     */
    [k: string]: string[] | undefined;
  };
}
/**
 * One editable table per costing area (Premium; always on for now, decision on #1356).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CostingTables".
 */
export interface CostingTables {
  areas: {
    [k: string]: CostTable | undefined;
  };
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CostTable".
 */
export interface CostTable {
  /**
   * @maxItems 32
   */
  cols?: string[];
  /**
   * @maxItems 1000
   */
  rows?: string[][];
}
/**
 * A document with the state of its stored file (`GET`, `POST .../restore`).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DocumentOut".
 */
export interface DocumentOut {
  id: string;
  title: string;
  state: DocumentVersionState;
  size: number;
  mime: string;
  sha256: string;
  created_at: string;
  deleted_at?: string | null;
  deleted_by?: string | null;
  purge_after?: string | null;
  reject_code?: ErrorCode | null;
  parse_code?: ErrorCode | null;
  parse_report?: ParseReport | null;
  parent_document_id?: string | null;
  archive_path?: string | null;
  relevance?: DocumentRelevance | null;
}
/**
 * How useful the document is for the project's goal, read from its parsed content (#802).
 * Advisory only: it never blocks, rejects or deletes a document. `goal_sha256` is the goal it was
 * scored against, so a changed goal is visibly stale until the document is scored again.
 *
 * `method` says how it was scored (#1016): `llm` (the model read the document; every row stored
 * before #1016) or `embedding` (cosine similarity to the goal, ADR 0046), which also records the
 * embedding model and the best-matching passages. The new fields are optional, so stored rows
 * stay valid.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DocumentRelevance".
 */
export interface DocumentRelevance {
  level: RelevanceLevel;
  score: number;
  reason: string;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  goal_sha256: string;
  scored_at: string;
  method?: "llm" | "embedding";
  embed_model?: string | null;
  evidence?: RelevanceEvidence[];
}
/**
 * One passage that matched the goal, for an embedding score (#1016, ADR 0046): where it is
 * (the OKF chunk location, e.g. `sheet PCP, cell D3`), a short snippet and its cosine similarity
 * to the goal.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RelevanceEvidence".
 */
export interface RelevanceEvidence {
  location: string;
  snippet: string;
  similarity: number;
}
/**
 * `GET .../documents/{id}/access` (#895): a short-lived signed link to the stored original.
 *
 * `url` is relative to the API origin and is the credential, so it is never logged or stored.
 * The signature binds the tenant, the project, the document and `expires_at`; the file is always
 * served as an attachment. Only a released (scanned clean) document gets one. Every other state is
 * 409 `DOCUMENT_NOT_RELEASED`, a purged one 410 `GONE`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DocumentAccess".
 */
export interface DocumentAccess {
  url: string;
  expires_at: string;
  filename: string;
  mime: string;
}
/**
 * One deleted document that is due for purging (IDs only, like every workflow input).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PurgeTarget".
 */
export interface PurgeTarget {
  tenant_id: string;
  project_id: string;
  document_id: string;
}
/**
 * Input of the per-document purge activity; `as_of` is the workflow clock (workflow.now()).
 *
 * `round` is the outer `PurgeDeleted` loop iteration this target was listed in (0 for callers
 * outside the workflow, e.g. direct tests): it keys the Bar-2 run id (`purge_round_run_id`), so a
 * retry of the same round replays under the same grant and a later round gets its own.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PurgeRequest".
 */
export interface PurgeRequest {
  target: PurgeTarget;
  as_of: string;
  round?: number;
}
/**
 * What one `PurgeDeleted` run did. `failed` documents are retried by the next run.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PurgeResult".
 */
export interface PurgeResult {
  purged?: number;
  skipped?: number;
  failed?: number;
}
/**
 * What one `CleanupAbandonedUploads` run did (E4.12). `failed` files are retried next run.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CleanupResult".
 */
export interface CleanupResult {
  files_removed?: number;
  rows_deleted?: number;
  orphans?: number;
  failed?: number;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Notification".
 */
export interface Notification {
  id: string;
  project_id: string | null;
  workflow_id: string | null;
  type: NotificationType;
  title: string;
  body: string;
  link: string | null;
  created_at: string;
  read_at: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AuditEntry".
 */
export interface AuditEntry {
  id: string;
  action: string;
  entity_type: string;
  entity_id: string | null;
  actor_id: string;
  before: {
    [k: string]: unknown | undefined;
  } | null;
  after: {
    [k: string]: unknown | undefined;
  } | null;
  correlation_id: string;
  created_at: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BundleManifest".
 */
export interface BundleManifest {
  id: string;
  project_id: string;
  workflow_id?: string | null;
  knowledge_version: number;
  okf_version?: "1.0";
  sources: BundleSource[];
  master_snapshot_ref?: MasterSnapshotRef | null;
  parts: {
    [k: string]: PartRef | undefined;
  };
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BundleSource".
 */
export interface BundleSource {
  document_version_id: string;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  sha256: string;
  type?: "md";
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MasterSnapshotRef".
 */
export interface MasterSnapshotRef {
  snapshot_id: string;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  sha256: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PartRef".
 */
export interface PartRef {
  storage_key: string;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  sha256: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "OkfEntity".
 */
export interface OkfEntity {
  id: string;
  type: string;
  name: string;
  attributes?: {
    [k: string]: string | undefined;
  };
  /**
   * @minItems 1
   */
  source_refs: [SourceRef, ...SourceRef[]];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SourceRef".
 */
export interface SourceRef {
  document_version_id: string;
  chunk_id: string;
  location: SbamContracts_Okf__Location;
}
/**
 * Where a chunk is in its source (E4.5's doc.json provenance). `scope` is `document` when only
 * the whole document is known (no doc.json, or an entity found in no block).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "sbam_contracts__okf__Location".
 */
export interface SbamContracts_Okf__Location {
  scope?: "block" | "document";
  page?: number | null;
  sheet?: string | null;
  cell?: string | null;
  line?: number | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "OkfRelation".
 */
export interface OkfRelation {
  id: string;
  type: string;
  from: string;
  to: string;
  attributes?: {
    [k: string]: string | undefined;
  };
  /**
   * @minItems 1
   */
  source_refs: [SourceRef, ...SourceRef[]];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "OkfChunk".
 */
export interface OkfChunk {
  id: string;
  document_version_id: string;
  location: SbamContracts_Okf__Location;
  text: string;
  ocr?: string | null;
  unreadable?: boolean;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BundleCoverage".
 */
export interface BundleCoverage {
  documents: DocumentCoverage[];
  dropped_entities?: number;
  warnings?: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DocumentCoverage".
 */
export interface DocumentCoverage {
  document_version_id: string;
  status: CoverageStatus;
  chunks?: number;
  entities?: number;
  reason?: string | null;
}
/**
 * `GET P/knowledge`: this project's versions, newest first.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "KnowledgeVersionList".
 */
export interface KnowledgeVersionList {
  versions: KnowledgeVersionSummary[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "KnowledgeVersionSummary".
 */
export interface KnowledgeVersionSummary {
  id: string;
  version: number;
  status: string;
  coverage: KnowledgeCoverage;
  error_reason?: string | null;
  created_at: string;
  finished_at?: string | null;
  okf_sha256?: string | null;
  counts?: KnowledgeCounts;
  documents?: CoverageRow[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "KnowledgeCoverage".
 */
export interface KnowledgeCoverage {
  documents?: CoverageEntry[];
  masters_included?: number;
  master_documents?: number;
  entities?: number;
  relations?: number;
  chunks?: number;
  anchors?: AnchorCheck | null;
  extraction?: string | null;
  bundle?: BundleCoverage | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CoverageEntry".
 */
export interface CoverageEntry {
  document_version_id: string;
  status: SourceStatus;
  reason?: string | null;
}
/**
 * How many identifiers written in the documents (part numbers, RFQ numbers) became entities.
 * A graph can have any entity count; one that misses the documents' own identifiers is wrong.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AnchorCheck".
 */
export interface AnchorCheck {
  total?: number;
  found?: number;
  missing?: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "KnowledgeCounts".
 */
export interface KnowledgeCounts {
  documents?: number;
  entities?: number;
  relations?: number;
  chunks?: number;
}
/**
 * One document of a version, ready to show (E5.6): the bundle's view once it exists, else the
 * build's. `title` is the uploaded file's name; `reason` is a code, shown as text.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CoverageRow".
 */
export interface CoverageRow {
  document_version_id: string;
  document_id?: string | null;
  title: string;
  status: string;
  chunks?: number;
  entities?: number;
  reason?: string | null;
}
/**
 * `GET P/knowledge/{kv_id}/graph`: nodes sorted by id; each edge on its `from` node's page.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "KnowledgeGraphPage".
 */
export interface KnowledgeGraphPage {
  knowledge_version_id: string;
  status: string;
  nodes: GraphApiNode[];
  edges: GraphApiEdge[];
  next_cursor?: string | null;
  total_estimate: number;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GraphApiNode".
 */
export interface GraphApiNode {
  id: string;
  type: string;
  name: string;
  degree?: number;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GraphApiEdge".
 */
export interface GraphApiEdge {
  id: string;
  type: string;
  from: string;
  to: string;
  external?: boolean;
}
/**
 * `GET P/knowledge/{kv_id}/nodes/{node_id}`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "KnowledgeNodeDetail".
 */
export interface KnowledgeNodeDetail {
  knowledge_version_id: string;
  status: string;
  node: GraphApiNode;
  neighbours: GraphApiNode[];
  has_more?: boolean;
  source_passages: SourcePassage[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SourcePassage".
 */
export interface SourcePassage {
  document_version_id: string;
  title: string;
  location: SbamContracts_Okf__Location;
  text: string;
  truncated?: boolean;
}
/**
 * `GET P/knowledge/{kv_id}/diff?against={older}`: what the graph gained and lost between two
 * versions. An entity is the same when its name is the same (ignoring case and spacing): node ids
 * change whenever the graph is rebuilt, names are what people recognise.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "KnowledgeDiff".
 */
export interface KnowledgeDiff {
  knowledge_version_id: string;
  against_version_id: string;
  version: number;
  against_version: number;
  added: number;
  removed: number;
  unchanged: number;
  retyped: number;
  relations_added: number;
  relations_removed: number;
  added_entities?: DiffEntity[];
  removed_entities?: DiffEntity[];
  documents_added?: string[];
  documents_removed?: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DiffEntity".
 */
export interface DiffEntity {
  name: string;
  type: string;
  degree?: number;
}
/**
 * `GET P/knowledge/{kv_id}/verify`: the version and its stored pairs (None: not asked yet).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "KnowledgeVerifyOut".
 */
export interface KnowledgeVerifyOut {
  knowledge_version_id: string;
  version: number;
  status: string;
  verification?: KnowledgeVerification | null;
}
/**
 * Stored on the knowledge version (`knowledge_versions.verification`). FAILED carries a code
 * (`error`), never model or document text.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "KnowledgeVerification".
 */
export interface KnowledgeVerification {
  state: "READY" | "FAILED";
  pairs?: VerifyPair[];
  error?: string | null;
  generated_at: string;
}
/**
 * A question about the project's material, and the answer the graph gives.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "VerifyPair".
 */
export interface VerifyPair {
  /**
   * Pattern: `\S`
   */
  question: string;
  /**
   * Pattern: `\S`
   */
  answer: string;
}
/**
 * The stubs for one API reference (`S.external_data` entry `name`).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MockDefinition".
 */
export interface MockDefinition {
  name: string;
  /**
   * @minItems 1
   * @maxItems 200
   */
  stubs: [MockStub, ...MockStub[]];
}
/**
 * What one route answers. `responses` is the per-call sequence: the first call gets the first
 * entry, and the last entry answers every call after that.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MockStub".
 */
export interface MockStub {
  /**
   * Pattern: `^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`
   */
  id: string;
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  /**
   * Pattern: `^/[A-Za-z0-9._~!$&'()*+,;=:@%/{}-]*$`
   */
  path: string;
  /**
   * only for this case; absent = every case without its own stub
   */
  case?: string | null;
  /**
   * @minItems 1
   * @maxItems 10
   */
  responses:
    | [MockResponse]
    | [MockResponse, MockResponse]
    | [MockResponse, MockResponse, MockResponse]
    | [MockResponse, MockResponse, MockResponse, MockResponse]
    | [MockResponse, MockResponse, MockResponse, MockResponse, MockResponse]
    | [MockResponse, MockResponse, MockResponse, MockResponse, MockResponse, MockResponse]
    | [MockResponse, MockResponse, MockResponse, MockResponse, MockResponse, MockResponse, MockResponse]
    | [MockResponse, MockResponse, MockResponse, MockResponse, MockResponse, MockResponse, MockResponse, MockResponse]
    | [
        MockResponse,
        MockResponse,
        MockResponse,
        MockResponse,
        MockResponse,
        MockResponse,
        MockResponse,
        MockResponse,
        MockResponse
      ]
    | [
        MockResponse,
        MockResponse,
        MockResponse,
        MockResponse,
        MockResponse,
        MockResponse,
        MockResponse,
        MockResponse,
        MockResponse,
        MockResponse
      ];
}
/**
 * One answer: a status and a JSON body (absent = an empty body).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MockResponse".
 */
export interface MockResponse {
  status: number;
  body?: JsonValue;
}
/**
 * `PUT /_control/runs/{run_id}`: every definition of the dataset, for one sandbox run.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MockRunSetup".
 */
export interface MockRunSetup {
  /**
   * @minItems 1
   */
  definitions: [MockDefinition, ...MockDefinition[]];
}
/**
 * `GET /_control/runs/{run_id}/journal`: the run's request journal, stored with its logs.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "MockJournal".
 */
export interface MockJournal {
  /**
   * Pattern: `^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$`
   */
  run_id: string;
  entries: JournalEntry[];
  /**
   * oldest entries discarded once the journal is full
   */
  dropped?: number;
}
/**
 * One request the service saw, in order. Bodies are never recorded.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "JournalEntry".
 */
export interface JournalEntry {
  n: number;
  case: string | null;
  method: string;
  path: string;
  stub_id: string;
  response_index: number | null;
  status: number;
}
/**
 * What `sbam-testgen` may answer (E13.4): at least three cases, PASS_FIRST and ESCALATION and
 * one more of PASS_AFTER_RETRY, NO_OP or EDGE, with distinct names.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TestgenOutput".
 */
export interface TestgenOutput {
  /**
   * @minItems 3
   * @maxItems 8
   */
  cases:
    | [GeneratedCase, GeneratedCase, GeneratedCase]
    | [GeneratedCase, GeneratedCase, GeneratedCase, GeneratedCase]
    | [GeneratedCase, GeneratedCase, GeneratedCase, GeneratedCase, GeneratedCase]
    | [GeneratedCase, GeneratedCase, GeneratedCase, GeneratedCase, GeneratedCase, GeneratedCase]
    | [GeneratedCase, GeneratedCase, GeneratedCase, GeneratedCase, GeneratedCase, GeneratedCase, GeneratedCase]
    | [
        GeneratedCase,
        GeneratedCase,
        GeneratedCase,
        GeneratedCase,
        GeneratedCase,
        GeneratedCase,
        GeneratedCase,
        GeneratedCase
      ];
}
/**
 * One case of the model's answer: a generated kind and a terminal state that kind can reach.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GeneratedCase".
 */
export interface GeneratedCase {
  name: string;
  input: {
    [k: string]: JsonValue | undefined;
  };
  /**
   * @maxItems 500
   */
  initial_state?: string[];
  /**
   * @maxItems 10
   */
  state_script?:
    | []
    | [string[]]
    | [string[], string[]]
    | [string[], string[], string[]]
    | [string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[], string[], string[], string[]];
  expected_terminal: ExpectedTerminal;
  expected_output?: {
    [k: string]: JsonValue | undefined;
  } | null;
  /**
   * @maxItems 50
   */
  assertions?: Assertion[];
  kind: CaseKind;
}
/**
 * An expectation beyond the terminal state and the output (an `N` assertion: the `ui_updates`
 * the harness must emit, a handoff row, a pass count).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Assertion".
 */
export interface Assertion {
  /**
   * Pattern: `^[a-z][a-z0-9_]{0,59}$`
   */
  type: string;
  value?: JsonValue;
}
/**
 * `GET W/sub-skills/{sub_id}/tests`: the current dataset, or none before generation. `ETag` is
 * its `sha256`. (The last Promptfoo results join this answer with E13.6.)
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TestsResponse".
 */
export interface TestsResponse {
  dataset?: TestDatasetOut | null;
  /**
   * the Sub-Skill's closed `contracts.input_schema` a case `input` must validate against (E13.7: the panel checks it before saving; the server still decides)
   */
  input_schema?: {
    [k: string]: JsonValue | undefined;
  } | null;
}
/**
 * One version of a Sub-Skill's test data. `synthetic` is always true.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TestDatasetOut".
 */
export interface TestDatasetOut {
  version: number;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  sha256: string;
  synthetic?: true;
  edited_by_fde: boolean;
  files_keys: string[];
  /**
   * the mock definitions of its API references (E13.5)
   */
  mocks_keys?: string[];
  created_at: string;
  cases: TestCaseOut[];
}
/**
 * A stored case, as the API answers it.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TestCaseOut".
 */
export interface TestCaseOut {
  name: string;
  input: {
    [k: string]: JsonValue | undefined;
  };
  /**
   * @maxItems 500
   */
  initial_state?: string[];
  /**
   * @maxItems 10
   */
  state_script?:
    | []
    | [string[]]
    | [string[], string[]]
    | [string[], string[], string[]]
    | [string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[], string[], string[], string[]];
  expected_terminal: ExpectedTerminal;
  expected_output?: {
    [k: string]: JsonValue | undefined;
  } | null;
  /**
   * @maxItems 50
   */
  assertions?: Assertion[];
  id: string;
  kind: CaseKind;
}
/**
 * `PUT W/sub-skills/{sub_id}/tests/cases/{case_id}` with `If-Match`: the parts of a case an FDE
 * may change. `name` and `kind` are fixed; at least one field must be sent.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CasePut".
 */
export interface CasePut {
  input?: {
    [k: string]: JsonValue | undefined;
  } | null;
  initial_state?: string[] | null;
  state_script?:
    | []
    | [string[]]
    | [string[], string[]]
    | [string[], string[], string[]]
    | [string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[], string[], string[], string[]]
    | null;
  expected_terminal?: ExpectedTerminal | null;
  expected_output?: {
    [k: string]: JsonValue | undefined;
  } | null;
  assertions?: Assertion[] | null;
}
/**
 * `POST W/sub-skills/{sub_id}/tests/cases` with `If-Match`: a new case; the server sets the
 * kind (`FDE`), so it is not part of the body.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CasePost".
 */
export interface CasePost {
  name: string;
  input: {
    [k: string]: JsonValue | undefined;
  };
  /**
   * @maxItems 500
   */
  initial_state?: string[];
  /**
   * @maxItems 10
   */
  state_script?:
    | []
    | [string[]]
    | [string[], string[]]
    | [string[], string[], string[]]
    | [string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[], string[], string[]]
    | [string[], string[], string[], string[], string[], string[], string[], string[], string[], string[]];
  expected_terminal: ExpectedTerminal;
  expected_output?: {
    [k: string]: JsonValue | undefined;
  } | null;
  /**
   * @maxItems 50
   */
  assertions?: Assertion[];
}
/**
 * The suite for one Sub-Skill build: at least three cases, all of which must pass.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Suite".
 */
export interface Suite {
  suite_version?: "1";
  bounds: SuiteBounds;
  output_schema: {
    [k: string]: JsonValue | undefined;
  };
  /**
   * @minItems 3
   * @maxItems 20
   */
  cases:
    | [SuiteCase, SuiteCase, SuiteCase]
    | [SuiteCase, SuiteCase, SuiteCase, SuiteCase]
    | [SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase]
    | [SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase]
    | [SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase]
    | [SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase]
    | [SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase]
    | [SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase, SuiteCase]
    | [
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase
      ]
    | [
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase
      ]
    | [
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase
      ]
    | [
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase
      ]
    | [
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase
      ]
    | [
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase
      ]
    | [
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase
      ]
    | [
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase
      ]
    | [
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase
      ]
    | [
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase,
        SuiteCase
      ];
}
/**
 * The V bounds the assertions read, as the manifest declares them.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SuiteBounds".
 */
export interface SuiteBounds {
  max_iterations: number;
  budget_ms: number;
  /**
   * @maxItems 200
   */
  handoff_fields?: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SuiteCase".
 */
export interface SuiteCase {
  name: string;
  kind: CaseKind;
  input: {
    [k: string]: JsonValue | undefined;
  };
  expected_terminal: "SUCCESS" | "ESCALATED" | "NO_OP";
  /**
   * @minItems 1
   * @maxItems 100
   */
  assertions: [SuiteAssertion, ...SuiteAssertion[]];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SuiteAssertion".
 */
export interface SuiteAssertion {
  type: AssertionType;
  value?: JsonValue;
}
/**
 * A stored Promptfoo run (`test_runs`): per case per assertion, and the totals by case.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TestRunOut".
 */
export interface TestRunOut {
  id: string;
  sub_skill_id: string;
  code_attempt_id: string;
  sandbox_run_id: string;
  /**
   * Pattern: `^[0-9a-f]{64}$`
   */
  suite_sha256: string;
  state: TestRunState;
  total: number;
  passed: number;
  failed: number;
  non_certifying?: boolean;
  /**
   * @maxItems 2000
   */
  results: AssertionResult[];
  report_key?: string | null;
  created_at: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "AssertionResult".
 */
export interface AssertionResult {
  case: string;
  type: AssertionType;
  passed: boolean;
  message?: string;
}
/**
 * `GET W/sub-skills/{sub_id}/test-runs`: the runs, newest first (empty before any).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TestRunsResponse".
 */
export interface TestRunsResponse {
  /**
   * @maxItems 100
   */
  runs?: TestRunOut[];
}
/**
 * `GET W/sub-skills/{sub_id}/test-runs/{run_id}/traces`: the run's traces, one per case.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TestRunTraces".
 */
export interface TestRunTraces {
  run_id: string;
  /**
   * @maxItems 20
   */
  traces?:
    | []
    | [HarnessTrace]
    | [HarnessTrace, HarnessTrace]
    | [HarnessTrace, HarnessTrace, HarnessTrace]
    | [HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace]
    | [HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace]
    | [HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace]
    | [HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace]
    | [HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace, HarnessTrace]
    | [
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace
      ]
    | [
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace
      ]
    | [
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace
      ]
    | [
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace
      ]
    | [
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace
      ]
    | [
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace
      ]
    | [
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace
      ]
    | [
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace
      ]
    | [
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace
      ]
    | [
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace
      ]
    | [
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace
      ]
    | [
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace,
        HarnessTrace
      ];
}
/**
 * The harness output. A failed case has `error` set and no terminal state.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "HarnessTrace".
 */
export interface HarnessTrace {
  case_id: string;
  terminal: ("SUCCESS" | "ESCALATED" | "NO_OP") | null;
  iterations: number;
  passes: PassRecord[];
  ui_updates: string[];
  handoff_rows: number;
  error?: HarnessError | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PassRecord".
 */
export interface PassRecord {
  pass: number;
  fresh_state: {
    [k: string]: JsonValue | undefined;
  };
  action_output: {
    [k: string]: JsonValue | undefined;
  };
  check_output: {
    [k: string]: JsonValue | undefined;
  };
  action_ms: number;
  check_ms: number;
  ui_update: string;
  gate_eval: GateEval;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "GateEval".
 */
export interface GateEval {
  success: boolean;
  escalation: boolean;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "HarnessError".
 */
export interface HarnessError {
  category:
    | "IMPORT_ERROR"
    | "RUNTIME_ERROR"
    | "TIMEOUT"
    | "OOM"
    | "OUTPUT_SCHEMA_MISMATCH"
    | "ASSERTION_FAILED"
    | "EGRESS_BLOCKED"
    | "INFRA_ERROR";
  pass: number;
  step: "action" | "check" | "handoff" | "gate";
  message: string;
  budget_exceeded?: boolean;
  elapsed_ms: number;
}
/**
 * By `cache_key` (one answer) or by `prompt_id` (every answer of that prompt, optionally of
 * one `prompt_version`), in the caller's tenant.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LlmCacheInvalidate".
 */
export interface LlmCacheInvalidate {
  cache_key?: string | null;
  prompt_id?: string | null;
  prompt_version?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LlmCacheInvalidated".
 */
export interface LlmCacheInvalidated {
  invalidated: number;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LlmUsage".
 */
export interface LlmUsage {
  /**
   * Pattern: `^\d+\.\d{4}$`
   */
  total_usd: string;
  calls: number;
  tokens_in: number;
  tokens_out: number;
  stages: LlmUsageStage[];
}
/**
 * One model alias (`sbam-sow`, `sbam-knowledge`, ...): what it was used for is in its name.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LlmUsageStage".
 */
export interface LlmUsageStage {
  alias: string;
  calls: number;
  failed: number;
  tokens_in: number;
  tokens_out: number;
  /**
   * Pattern: `^\d+\.\d{4}$`
   */
  cost_usd: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Preflight".
 */
export interface Preflight {
  status: CheckStatus;
  checks: PreflightCheck[];
  checked_at: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PreflightCheck".
 */
export interface PreflightCheck {
  /**
   * Pattern: `^[a-z_]{1,40}$`
   */
  id: string;
  name: string;
  status: CheckStatus;
  reason?: string | null;
  fix?: string | null;
}
/**
 * VM resources and time. Anything outside the policy is rejected, never clamped.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SandboxLimits".
 */
export interface SandboxLimits {
  cpu?: number;
  memory_mb?: number;
  case_timeout_s?: number;
  max_output_bytes?: number;
}
/**
 * `runtime.network.allowlist` of a Sub-Skill. The platform adds the mock API on its own.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EgressPolicy".
 */
export interface EgressPolicy {
  /**
   * @maxItems 50
   */
  allow?: string[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "EgressEvent".
 */
export interface EgressEvent {
  vm_id: string;
  at: string;
  dst_host: string;
  dst_port: number;
  verdict: EgressVerdict;
  source: EgressSource;
  reason?: string | null;
}
/**
 * One row of `sandbox_runs` as the API returns it (TD §7.7).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SandboxRun".
 */
export interface SandboxRun {
  id: string;
  code_attempt_id: string;
  dataset_id: string;
  run_no: number;
  mode: SandboxMode;
  status: SandboxRunStatus;
  /**
   * Pattern: `^sha256:[0-9a-f]{64}$`
   */
  runtime_digest: string;
  vm_id?: string | null;
  duration_ms?: number | null;
  exit_code?: number | null;
  failure_category?: FailureCategory | null;
  infra_reason?: InfraReason | null;
  egress_log_key?: string | null;
  outputs_key?: string | null;
  logs_key?: string | null;
  truncated?: boolean;
  started_at: string;
  finished_at?: string | null;
}
/**
 * `/work/request.json`, the only way data reaches the runner besides the files it reads.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RunnerRequest".
 */
export interface RunnerRequest {
  schema_version?: 1;
  limits: SandboxLimits;
  mode: SandboxMode;
  /**
   * Pattern: `^[A-Za-z_][A-Za-z0-9_.]*$`
   */
  tool_module: string;
  loop_spec: {
    [k: string]: JsonValue | undefined;
  };
  harness: HarnessConfig;
  /**
   * Pattern: `^[a-z_][a-z0-9_]{0,62}$`
   */
  handoff_table: string;
  /**
   * @minItems 1
   */
  cases: [
    {
      [k: string]: JsonValue | undefined;
    },
    ...{
      [k: string]: JsonValue | undefined;
    }[]
  ];
  /**
   * @maxItems 50
   */
  egress_probe?: string[];
}
/**
 * What the harness needs from the Sub-Skill's ISATVON that the loop spec does not carry:
 * which two tools drive a pass, how fresh state is keyed, what a handoff row holds and what the
 * Sub-Skill says to the user. Built by the worker from the stored Sub-Skill, never from the
 * bundle under test.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "HarnessConfig".
 */
export interface HarnessConfig {
  /**
   * Pattern: `^[A-Za-z_][A-Za-z0-9_]{0,99}$`
   */
  action_tool: string;
  /**
   * Pattern: `^[A-Za-z_][A-Za-z0-9_]{0,99}$`
   */
  fixed_check_tool: string;
  /**
   * @maxItems 50
   *
   * Items: Pattern: `^[A-Za-z_][A-Za-z0-9_]{0,99}$`
   */
  fresh_state_parameters: string[];
  /**
   * @maxItems 50
   *
   * Items: Pattern: `^[A-Za-z_][A-Za-z0-9_]{0,99}$`
   */
  required_inputs: string[];
  /**
   * Pattern: `^[A-Za-z_][A-Za-z0-9_]{0,99}$`
   */
  key_field: string;
  /**
   * @minItems 1
   * @maxItems 50
   *
   * Items: Pattern: `^[A-Za-z_][A-Za-z0-9_]{0,99}$`
   */
  handoff_fields: [string, ...string[]];
  /**
   * @maxItems 20
   */
  ui_updates:
    | []
    | [string]
    | [string, string]
    | [string, string, string]
    | [string, string, string, string]
    | [string, string, string, string, string]
    | [string, string, string, string, string, string]
    | [string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string, string, string]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ];
}
/**
 * `/work/out/outputs.json`, written by the runner as its last act.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RunnerOutputs".
 */
export interface RunnerOutputs {
  schema_version?: 1;
  /**
   * Pattern: `^sha256:[0-9a-f]{64}$`
   */
  runtime_digest: string;
  cases: RunnerCaseResult[];
  resources: RunnerResources;
  mode: SandboxMode;
}
/**
 * One test case's outcome. `trace` is a `HarnessTrace` object, validated by the worker.
 *
 * `handoff_rows` is the case's append-only table as the database holds it after the run (the
 * "handoff rows dump" of the issue): evidence of what the bundle really wrote, not what the
 * harness counted.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RunnerCaseResult".
 */
export interface RunnerCaseResult {
  case_id: string;
  expected_terminal: "SUCCESS" | "ESCALATED" | "NO_OP";
  terminal: ("SUCCESS" | "ESCALATED" | "NO_OP") | null;
  passed: boolean;
  failure_category?: FailureCategory | null;
  truncated?: boolean;
  trace: {
    [k: string]: JsonValue | undefined;
  };
  /**
   * @maxItems 1000
   */
  handoff_rows?: {
    [k: string]: JsonValue | undefined;
  }[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RunnerResources".
 */
export interface RunnerResources {
  wall_ms: number;
  cpu_ms: number;
  peak_rss_kb: number;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoDecision".
 */
export interface RepoDecision {
  sub_skill_id: string;
  outcome: RepoOutcome;
  /**
   * @maxItems 20
   */
  candidates?:
    | []
    | [RepoCandidate]
    | [RepoCandidate, RepoCandidate]
    | [RepoCandidate, RepoCandidate, RepoCandidate]
    | [RepoCandidate, RepoCandidate, RepoCandidate, RepoCandidate]
    | [RepoCandidate, RepoCandidate, RepoCandidate, RepoCandidate, RepoCandidate]
    | [RepoCandidate, RepoCandidate, RepoCandidate, RepoCandidate, RepoCandidate, RepoCandidate]
    | [RepoCandidate, RepoCandidate, RepoCandidate, RepoCandidate, RepoCandidate, RepoCandidate, RepoCandidate]
    | [
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate
      ]
    | [
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate
      ]
    | [
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate
      ]
    | [
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate
      ]
    | [
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate
      ]
    | [
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate
      ]
    | [
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate
      ]
    | [
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate
      ]
    | [
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate
      ]
    | [
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate
      ]
    | [
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate
      ]
    | [
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate
      ]
    | [
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate,
        RepoCandidate
      ];
  chosen?: RepoChoice | null;
  decided_by: DecidedBy;
  actor_id?: string | null;
  decided_at: string;
  reason: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoCandidate".
 */
export interface RepoCandidate {
  /**
   * Pattern: `^https://[A-Za-z0-9.-]+(:\d{1,5})?(/[^\s?#@]*)?$`
   */
  url: string;
  source: RepoSource;
  score: number;
  licence?: string | null;
  /**
   * @maxItems 8
   */
  reasons?:
    | []
    | [string]
    | [string, string]
    | [string, string, string]
    | [string, string, string, string]
    | [string, string, string, string, string]
    | [string, string, string, string, string, string]
    | [string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoChoice".
 */
export interface RepoChoice {
  /**
   * Pattern: `^https://[A-Za-z0-9.-]+(:\d{1,5})?(/[^\s?#@]*)?$`
   */
  url: string;
  commit?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoCatalog".
 */
export interface RepoCatalog {
  project_id: string;
  structure_version: string;
  /**
   * @maxItems 500
   */
  candidates?: CatalogCandidate[];
  /**
   * @maxItems 500
   */
  rejected?: CatalogRejection[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CatalogCandidate".
 */
export interface CatalogCandidate {
  id: string;
  /**
   * Pattern: `^https://[A-Za-z0-9.-]+(:\d{1,5})?(/[^\s?#@]*)?$`
   */
  url: string;
  ref?: string | null;
  notes?: string;
  source: RepoSource;
  master_entry_id: string;
  stable_id: string;
  row_label?: string | null;
  agent_name?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CatalogRejection".
 */
export interface CatalogRejection {
  value: string;
  reason: RejectReason;
  source: RepoSource;
  master_entry_id: string;
  stable_id: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoScanReport".
 */
export interface RepoScanReport {
  /**
   * Pattern: `^https://[A-Za-z0-9.-]+(:\d{1,5})?(/[^\s?#@]*)?$`
   */
  url: string;
  host: string;
  ref?: string | null;
  commit?: string | null;
  decision: FetchDecision;
  /**
   * @maxItems 10
   */
  refusals?:
    | []
    | [RefusalReason]
    | [RefusalReason, RefusalReason]
    | [RefusalReason, RefusalReason, RefusalReason]
    | [RefusalReason, RefusalReason, RefusalReason, RefusalReason]
    | [RefusalReason, RefusalReason, RefusalReason, RefusalReason, RefusalReason]
    | [RefusalReason, RefusalReason, RefusalReason, RefusalReason, RefusalReason, RefusalReason]
    | [RefusalReason, RefusalReason, RefusalReason, RefusalReason, RefusalReason, RefusalReason, RefusalReason]
    | [
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason
      ]
    | [
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason
      ]
    | [
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason,
        RefusalReason
      ];
  licence?: LicenceFinding | null;
  /**
   * @maxItems 500
   */
  dependency_licences?: DependencyLicence[];
  /**
   * @maxItems 500
   */
  vulnerabilities?: VulnFinding[];
  /**
   * @maxItems 500
   */
  static_findings?: StaticFinding[];
  /**
   * @maxItems 100
   */
  clam_findings?: ClamFinding[];
  files_scanned?: number;
  /**
   * @maxItems 100
   */
  unsafe_paths?: string[];
  health?: Health;
  bundle_sha256?: string | null;
  bundle_files?: number;
  /**
   * @maxItems 20
   */
  notes?:
    | []
    | [string]
    | [string, string]
    | [string, string, string]
    | [string, string, string, string]
    | [string, string, string, string, string]
    | [string, string, string, string, string, string]
    | [string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string, string, string, string, string]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ]
    | [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string
      ];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LicenceFinding".
 */
export interface LicenceFinding {
  spdx?: string | null;
  source: string;
  verdict: LicenceVerdict;
  override?: LicenceOverride | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LicenceOverride".
 */
export interface LicenceOverride {
  reason: string;
  by: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "DependencyLicence".
 */
export interface DependencyLicence {
  ecosystem: string;
  name: string;
  version: string;
  spdx?: string | null;
  verdict: LicenceVerdict;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "VulnFinding".
 */
export interface VulnFinding {
  ecosystem: string;
  package: string;
  version: string;
  id: string;
  summary?: string;
  severity?: SbamContracts_RepoScan__Severity;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StaticFinding".
 */
export interface StaticFinding {
  tool: string;
  rule: string;
  path: string;
  line?: number;
  severity?: SbamContracts_RepoScan__Severity;
  message?: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ClamFinding".
 */
export interface ClamFinding {
  path: string;
  signature: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Health".
 */
export interface Health {
  last_commit_at?: string | null;
  last_release_at?: string | null;
  archived?: boolean | null;
  /**
   * @maxItems 10
   */
  flags?:
    | []
    | [string]
    | [string, string]
    | [string, string, string]
    | [string, string, string, string]
    | [string, string, string, string, string]
    | [string, string, string, string, string, string]
    | [string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string, string, string];
}
/**
 * What the model answers when asked which candidates fit a Sub-Skill. Advice only: the
 * chooser (#756) validates every id against the catalog and applies the ADR 0028 rules.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoScoutAnswer".
 */
export interface RepoScoutAnswer {
  /**
   * @maxItems 500
   */
  scores?: ScoutScore[];
}
/**
 * How well one catalog candidate fits the Sub-Skill, as the repo scout judged it (#759).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ScoutScore".
 */
export interface ScoutScore {
  candidate_id: string;
  score: number;
  /**
   * @maxItems 8
   */
  reasons?:
    | []
    | [string]
    | [string, string]
    | [string, string, string]
    | [string, string, string, string]
    | [string, string, string, string, string]
    | [string, string, string, string, string, string]
    | [string, string, string, string, string, string, string]
    | [string, string, string, string, string, string, string, string];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoQuestion".
 */
export interface RepoQuestion {
  sub_skill_id: string;
  kind: RepoQuestionKind;
  /**
   * @maxItems 5
   */
  candidates?:
    | []
    | [RepoCandidate]
    | [RepoCandidate, RepoCandidate]
    | [RepoCandidate, RepoCandidate, RepoCandidate]
    | [RepoCandidate, RepoCandidate, RepoCandidate, RepoCandidate]
    | [RepoCandidate, RepoCandidate, RepoCandidate, RepoCandidate, RepoCandidate];
  asked_at: string;
}
/**
 * Body of the answer. `url` is required to choose and absent for "no repository".
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoAnswerRequest".
 */
export interface RepoAnswerRequest {
  action: RepoAnswerAction;
  url?: string | null;
}
/**
 * 202 body: the build that was told the FDE's answer.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoAnswered".
 */
export interface RepoAnswered {
  sub_skill_id: string;
  build_no: number;
}
/**
 * `questions`: builds waiting for the FDE (empty: nothing to decide). `decisions`: the
 * repository decisions already recorded for the Workflow's Sub-Skills, newest per Sub-Skill.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RepoQuestions".
 */
export interface RepoQuestions {
  workflow_id: string;
  /**
   * @maxItems 200
   */
  questions?: PendingRepoQuestion[];
  /**
   * @maxItems 200
   */
  decisions?: RepoDecision[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "PendingRepoQuestion".
 */
export interface PendingRepoQuestion {
  question: RepoQuestion;
  sub_skill_name?: string | null;
  build_no?: number | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RegisteredWorkflow".
 */
export interface RegisteredWorkflow {
  workflow_id: string;
  /**
   * Pattern: `^\d+\.0\.\d+$`
   */
  version: string;
  /**
   * Pattern: `^wf_[a-z0-9]+(_[a-z0-9]+)*$`
   */
  registry_name: string;
  registry_id: string;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  image_digest: string;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  manifest_hash: string;
  certification_id: string;
  owner: string;
  /**
   * @minItems 2
   */
  tools: [McpToolEntry, McpToolEntry, ...McpToolEntry[]];
  ui_bundle?: UiBundleEntry | null;
  kind: RegistryKind;
  status: RegistryStatus;
  registered_at: string;
  superseded_at?: string | null;
  superseded_by?: string | null;
}
/**
 * What the Staging screen reads: the current deployment, its health and the history.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StagingStatus".
 */
export interface StagingStatus {
  workflow_id: string;
  state: StagingState;
  health: StagingHealth;
  current?: StagingDeployment | null;
  ui_url?: string | null;
  mcp_url?: string | null;
  /**
   * @maxItems 100
   */
  history?: StagingDeployment[];
}
/**
 * One Staging deployment as the runtime recorded it (kept for every version).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StagingDeployment".
 */
export interface StagingDeployment {
  /**
   * Pattern: `^\d+\.0\.\d+$`
   */
  version: string;
  /**
   * Pattern: `^wf_[a-z0-9]+(_[a-z0-9]+)*$`
   */
  registry_name: string;
  state: StagingState;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  image_digest: string;
  ui_bundle_digest?: string | null;
  /**
   * @maxItems 200
   */
  egress_allowed_hosts?: string[];
  egress_enforced?: boolean;
  /**
   * @maxItems 200
   */
  secret_names?: string[];
  started_at?: string | null;
  stopped_at?: string | null;
  superseded_by?: string | null;
  detail?: string | null;
}
/**
 * What the Validation screen shows: the checks, the secrets gate, and what Commit did.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CommitStatus".
 */
export interface CommitStatus {
  workflow_id: string;
  manifest_hash?: string | null;
  ready: boolean;
  /**
   * @maxItems 500
   */
  checks?: CommitCheck[];
  /**
   * @maxItems 500
   */
  blockers?: Blocker[];
  state: CommitState;
  registration?: RegisteredWorkflow | null;
  staging?: StagingStartResult | null;
  committed_by?: string | null;
  committed_at?: string | null;
  run?: Run | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CommitCheck".
 */
export interface CommitCheck {
  name: CommitCheckName;
  passed: boolean;
  reason?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Blocker".
 */
export interface Blocker {
  name: string;
  reason: BlockerReason;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StagingStartResult".
 */
export interface StagingStartResult {
  status: StagingStartStatus;
  detail?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CommitAccepted".
 */
export interface CommitAccepted {
  run: Run;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  manifest_hash: string;
}
/**
 * What the Staging runtime (#765) needs to start a committed Workflow. IDs, the digest that
 * was certified, and secret names: never a secret value.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "StagingStartRequest".
 */
export interface StagingStartRequest {
  tenant_id: string;
  project_id: string;
  workflow_id: string;
  /**
   * Pattern: `^\d+\.0\.\d+$`
   */
  version: string;
  /**
   * Pattern: `^wf_[a-z0-9]+(_[a-z0-9]+)*$`
   */
  registry_name: string;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  image_digest: string;
  /**
   * Pattern: `^(sha256:)?[0-9a-f]{64}$`
   */
  manifest_hash: string;
  ui_bundle_digest?: string | null;
  /**
   * @maxItems 200
   */
  secret_names?: string[];
  requested_by: string;
  run_id?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowRepositories".
 */
export interface WorkflowRepositories {
  workflow_id: string;
  repositories: WorkflowRepository[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowRepository".
 */
export interface WorkflowRepository {
  url: string;
  commit: string;
  licence?: string | null;
  repo_dir: string;
  sub_skills: string[];
  patches: PatchRecord[];
  report?: RepoScanReport | null;
  sbom: SbomComponent[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SbomComponent".
 */
export interface SbomComponent {
  kind: SbomKind;
  name: string;
  version: string;
  ecosystem?: string | null;
  licence?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowVersionList".
 */
export interface WorkflowVersionList {
  items: WorkflowVersion[];
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowVersion".
 */
export interface WorkflowVersion {
  id: string;
  workflow_id: string;
  /**
   * Pattern: `^\d+\.0\.\d+$`
   */
  version: string;
  sow_version_id: string;
  workflow_manifest_id: string;
  change_reason: string;
  frozen_at: string;
  superseded: boolean;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "NewVersionRequest".
 */
export interface NewVersionRequest {
  change_reason: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "NewVersionStarted".
 */
export interface NewVersionStarted {
  workflow_id: string;
  sub_skill_id: string;
  /**
   * Pattern: `^\d+\.0\.\d+$`
   */
  next_version: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CertificationTree".
 */
export interface CertificationTree {
  workflow_id: string;
  version: string;
  root: CertificationNode;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "CertificationNode".
 */
export interface CertificationNode {
  /**
   * Pattern: `^(WORKFLOW|MACRO_SKILL|SUB_SKILL)$`
   */
  kind: string;
  id: string;
  name: string;
  state: string;
  certified: boolean;
  certification_id?: string | null;
  content_sha256?: string | null;
  certified_at?: string | null;
  reused_from_version?: string | null;
  evidence?: NodeEvidence | null;
  pending?: string[];
  children?: CertificationNode[];
}
/**
 * Where a Sub-Skill certificate's evidence lives (ids only; the screens link to them).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "NodeEvidence".
 */
export interface NodeEvidence {
  code_attempt_id?: string | null;
  test_run_id?: string | null;
  sandbox_run_id?: string | null;
  bundle_sha256?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "WorkflowVersionDetail".
 */
export interface WorkflowVersionDetail {
  version: WorkflowVersion;
  skills?: VersionSkill[];
  lineage: Lineage;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "VersionSkill".
 */
export interface VersionSkill {
  skill_id: string;
  bundle_sha256?: string | null;
  certification_id?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Lineage".
 */
export interface Lineage {
  documents?: LineageDocument[];
  knowledge_version_id?: string | null;
  knowledge_version?: number | null;
  sow_version_id: string;
  sow_version?: number | null;
  workflow_manifest_id: string;
  manifest_sha256?: string | null;
  export?: LineageExport | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LineageDocument".
 */
export interface LineageDocument {
  document_version_id: string;
  title: string;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "LineageExport".
 */
export interface LineageExport {
  storage_key: string;
  sha256: string;
  size: number;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "VersionDiff".
 */
export interface VersionDiff {
  /**
   * Pattern: `^\d+\.0\.\d+$`
   */
  from_version: string;
  /**
   * Pattern: `^\d+\.0\.\d+$`
   */
  to_version: string;
  changed?: SkillChange[];
  unchanged?: number;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "SkillChange".
 */
export interface SkillChange {
  skill_id: string;
  /**
   * Pattern: `^(ADDED|REMOVED|CHANGED)$`
   */
  change: string;
  from_bundle?: string | null;
  to_bundle?: string | null;
}
/**
 * `202 Accepted` body of `POST W/versions/{version}/export`.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ExportAccepted".
 */
export interface ExportAccepted {
  run: Run;
  workflow_id: string;
  /**
   * Pattern: `^\d+\.0\.\d+$`
   */
  version: string;
}
/**
 * A project's caps.
 *
 * Every field has the ADR 0028 default, so `BudgetCaps()` is the platform default.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BudgetCaps".
 */
export interface BudgetCaps {
  sub_skill_tokens?: number;
  workflow_tokens?: number;
  knowledge_tokens?: number;
  first_alert_pct?: number;
  second_alert_pct?: number;
}
/**
 * What one build has used, as the workbench meter and the alerts read it.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "BudgetState".
 */
export interface BudgetState {
  scope: BudgetScope;
  used: number;
  cap: number;
  level: BudgetLevel;
  raised_once?: boolean;
  build_id?: string | null;
}
/**
 * `GET`/`PUT /admin/projects/{id}/token-caps` (#776): the caps of one project.
 *
 * `row_version` is the ETag (`If-Match` on PUT); it is 0 while nothing is stored, and then
 * `is_default` is true and `caps` are the platform defaults.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ProjectTokenCaps".
 */
export interface ProjectTokenCaps {
  caps: BudgetCaps;
  row_version: number;
  is_default: boolean;
}
/**
 * `GET /projects/{id}/token-budget` (#776): used against the cap per scope, for the meter.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "TokenMeter".
 */
export interface TokenMeter {
  scopes: BudgetState[];
  first_alert_pct: number;
  second_alert_pct: number;
}
/**
 * `POST .../token-budget/raise` (#776): a new cap for one scope, once per build.
 *
 * `build_id` is the build the meter names for that scope (the Temporal workflow id of its calls).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "RaiseCap".
 */
export interface RaiseCap {
  scope: BudgetScope;
  build_id: string;
  tokens: number;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Connection".
 */
export interface Connection {
  /**
   * Pattern: `^[A-Z_][A-Z0-9_]{0,127}$`
   */
  name: string;
  source: ConnectionSource;
  purpose?: string;
  where_to_get?: string;
  required: boolean;
  status: ConnectionStatus;
  masked_tail?: string;
  test_mode?: ConnectionTestMode;
  test_config?: ConnectionTestConfig | null;
  value_set_at?: string | null;
  value_set_by?: string | null;
  last_test_at?: string | null;
  last_test_outcome?: ConnectionTestOutcome | null;
  row_version?: number;
}
/**
 * Where and how to test a key. No value in here; a change makes the stored value untested.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ConnectionTestConfig".
 */
export interface ConnectionTestConfig {
  url: string;
  method?: ProbeMethod;
  auth?: AuthScheme;
  auth_name?: string | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ConnectionList".
 */
export interface ConnectionList {
  project_id: string;
  /**
   * @maxItems 500
   */
  connections?: Connection[];
}
/**
 * `PUT .../connections/{name}/value`. The only model in this module that carries a value.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ConnectionValueIn".
 */
export interface ConnectionValueIn {
  value: string;
}
/**
 * What a save answers: the entry, which clean-ups ran (names, never the value) and warnings.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ConnectionValueResult".
 */
export interface ConnectionValueResult {
  connection: Connection;
  /**
   * @maxItems 2
   */
  cleaned?: [] | [CleanStep] | [CleanStep, CleanStep];
  unexpected_name?: boolean;
  did_you_mean?: string | null;
}
/**
 * `PUT .../connections/{name}`: an entry's metadata. Any field left out is kept.
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ConnectionUpdate".
 */
export interface ConnectionUpdate {
  purpose?: string | null;
  where_to_get?: string | null;
  required?: boolean | null;
  test_mode?: ConnectionTestMode | null;
  test_config?: ConnectionTestConfig | null;
}
/**
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "ConnectionTestResult".
 */
export interface ConnectionTestResult {
  /**
   * Pattern: `^[A-Z_][A-Z0-9_]{0,127}$`
   */
  name: string;
  outcome: ConnectionTestOutcome;
  message: string;
  http_status_class?: number | null;
  tested_at: string;
  connection: Connection;
}
/**
 * Whether Commit may go on: every required connection is set and tested (ADR 0030, 10).
 *
 * This interface was referenced by `SbamContracts`'s JSON-Schema
 * via the `definition` "Readiness".
 */
export interface Readiness {
  workflow_id: string;
  ready: boolean;
  /**
   * @maxItems 500
   */
  blockers?: Blocker[];
}
