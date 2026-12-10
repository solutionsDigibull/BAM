"""Contracts of the schema review: does the generated schema really hold what the business needs?

The structural check (`schema_sql`) proves a schema is valid SQL for the throwaway database. This
module describes the *semantic* review that runs after it and before any coding agent starts (ADR
0052 and the architecture assessment of the schema reviewer). Nothing here changes a schema: the
reviewer reads, and recommends; a separate repair path writes a new version.

Two layers, so a model can never approve a schema by saying so:

* `SchemaReviewAnswer` is what the reviewer model answers: the requirement assessments and the
  findings (the analysis). It carries no status, no counts, no recommendation.
* `SchemaReview` is the authoritative record the platform builds from the answer. Its `status`,
  `coverage`, `repair_request` and `recommendation` are derived, and the validators below re-check
  every decision rule (APPROVED only with no finding and only COVERED or NOT_APPLICABLE results,
  and so on), so a record that breaks a rule cannot be constructed at all.

The requirement list is extracted once (`RequirementExtraction`, answered per evidence batch with
a ledger of every evidence id), stored with stable ids (`RequirementList`), and re-used by every
later round.
"""

import hashlib
from enum import StrEnum
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from sbam_contracts._jsonschema import contract_schema
from sbam_contracts.build_dashboard import Finding as GateFinding
from sbam_contracts.build_dashboard import GateStatus
from sbam_contracts.canonical import sha256_of

MAX_REQUIREMENTS: Final = 2_000
MAX_FINDINGS: Final = 300
MAX_REPAIR_ROUNDS: Final = 2
INLINE_FRAGMENT_BYTES: Final = 64 * 1024  # a larger fragment goes to StorageBackend, by reference

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2_000)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8_000)]
Ident = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Where = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
RequirementId = Annotated[str, Field(pattern=r"^REQ-[0-9a-f]{12}$")]
FindingId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,40}$")]


# --- vocabularies -------------------------------------------------------------------------------


class ReviewType(StrEnum):
    INITIAL = "INITIAL"
    REPAIR_RECHECK = "REPAIR_RECHECK"
    SCHEMA_GAP_ASSESSMENT = "SCHEMA_GAP_ASSESSMENT"


class ReviewStatus(StrEnum):
    APPROVED = "APPROVED"
    NEEDS_REPAIR = "NEEDS_REPAIR"
    BLOCKED = "BLOCKED"


class ArtifactType(StrEnum):
    SOW = "SOW"
    ISATVON = "ISATVON"
    CUSTOMER_DOCUMENT = "CUSTOMER_DOCUMENT"
    MASTERS = "MASTERS"  # the project's masters
    GOAL = "GOAL"  # the FDE's goal for the project
    SMOKE_TEST = "SMOKE_TEST"  # a result of the sample-data check


class RequirementResult(StrEnum):
    COVERED = "COVERED"
    PARTIALLY_COVERED = "PARTIALLY_COVERED"
    NOT_COVERED = "NOT_COVERED"
    INCORRECTLY_MAPPED = "INCORRECTLY_MAPPED"
    AMBIGUOUS = "AMBIGUOUS"
    NOT_APPLICABLE = "NOT_APPLICABLE"


SATISFIED: Final = frozenset({RequirementResult.COVERED, RequirementResult.NOT_APPLICABLE})
NEEDS_MAPPING: Final = frozenset(
    {
        RequirementResult.COVERED,
        RequirementResult.PARTIALLY_COVERED,
        RequirementResult.INCORRECTLY_MAPPED,
    }
)


class FindingCategory(StrEnum):
    MISSING_FIELD = "MISSING_FIELD"
    INCORRECT_TYPE = "INCORRECT_TYPE"
    WRONG_TABLE = "WRONG_TABLE"
    MISSING_TABLE = "MISSING_TABLE"
    MISSING_RELATIONSHIP = "MISSING_RELATIONSHIP"
    INCORRECT_CONSTRAINT = "INCORRECT_CONSTRAINT"  # nullability, uniqueness, checks, defaults
    DUPLICATE_DATA = "DUPLICATE_DATA"  # the same fact kept in two places
    REQUIREMENT_CONFLICT = "REQUIREMENT_CONFLICT"
    OTHER = "OTHER"


class ReviewSeverity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class ProposedAction(StrEnum):
    ADD_FIELD = "ADD_FIELD"
    MODIFY_FIELD = "MODIFY_FIELD"
    MOVE_FIELD = "MOVE_FIELD"
    ADD_TABLE = "ADD_TABLE"
    ADD_RELATIONSHIP = "ADD_RELATIONSHIP"
    MODIFY_CONSTRAINT = "MODIFY_CONSTRAINT"
    OTHER = "OTHER"


class RecommendationAction(StrEnum):
    APPROVE = "APPROVE"
    REPAIR = "REPAIR"
    ESCALATE = "ESCALATE"


class GapVerdict(StrEnum):
    GENUINE_GAP = "GENUINE_GAP"
    ALREADY_REPRESENTED = "ALREADY_REPRESENTED"
    AGENT_MISUNDERSTANDING = "AGENT_MISUNDERSTANDING"
    UNSUPPORTED_BY_REQUIREMENTS = "UNSUPPORTED_BY_REQUIREMENTS"
    AMBIGUOUS = "AMBIGUOUS"


# --- shared building blocks ---------------------------------------------------------------------


class SourceReference(BaseModel):
    """Where a requirement or a finding comes from. Never invented: it must exist there."""

    model_config = ConfigDict(extra="forbid")

    artifact_type: ArtifactType
    artifact_id: Ident
    location: Where


class ActualMapping(BaseModel):
    """Where the schema really keeps something."""

    model_config = ConfigDict(extra="forbid")

    table: Ident
    field: Ident | None = None
    actual_type: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = (
        None
    )


class RequirementAssessment(BaseModel):
    """One data-bearing requirement and how the schema answers it."""

    model_config = ConfigDict(extra="forbid")

    requirement_id: RequirementId
    requirement: Text
    source_references: Annotated[list[SourceReference], Field(min_length=1, max_length=50)]
    skill_id: Ident | None = None
    subskill_id: Ident | None = None
    expected_table: Ident | None = None
    expected_fields: list[Ident] = Field(default_factory=list, max_length=100)
    actual_mapping: list[ActualMapping] = Field(default_factory=list, max_length=100)
    result: RequirementResult
    explanation: LongText

    @model_validator(mode="after")
    def _a_mapping_backs_a_positive_result(self) -> "RequirementAssessment":
        if self.result in NEEDS_MAPPING and not self.actual_mapping:
            raise ValueError(f"{self.result.value} must name where the schema keeps it")
        return self


class ProposedChange(BaseModel):
    """A recommendation for the separate repair step. It is never applied by the reviewer."""

    model_config = ConfigDict(extra="forbid")

    action: ProposedAction
    table: Ident | None = None
    field: Ident | None = None
    suggested_type: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None
    ) = None
    details: LongText

    @model_validator(mode="after")
    def _the_action_names_what_it_changes(self) -> "ProposedChange":
        if self.action in {
            ProposedAction.ADD_FIELD,
            ProposedAction.MODIFY_FIELD,
            ProposedAction.MOVE_FIELD,
        } and (not self.table or not self.field):
            raise ValueError(f"{self.action.value} names a table and a field")
        if (
            self.action
            in {
                ProposedAction.ADD_TABLE,
                ProposedAction.ADD_RELATIONSHIP,
                ProposedAction.MODIFY_CONSTRAINT,
            }
            and not self.table
        ):
            raise ValueError(f"{self.action.value} names a table")
        return self


class SchemaFinding(BaseModel):
    """A problem in the schema, traceable to the requirements it breaks."""

    model_config = ConfigDict(extra="forbid")

    finding_id: FindingId
    category: FindingCategory
    severity: ReviewSeverity
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    description: LongText
    expected_state: LongText
    actual_state: LongText
    proposed_change: ProposedChange
    requirement_ids: Annotated[list[RequirementId], Field(min_length=1, max_length=100)]
    source_references: list[SourceReference] = Field(default_factory=list, max_length=50)
    affected_skills: list[Ident] = Field(default_factory=list, max_length=100)
    affected_subskills: list[Ident] = Field(default_factory=list, max_length=100)
    affected_tables: list[Ident] = Field(default_factory=list, max_length=100)
    confidence: Annotated[float, Field(ge=0.0, le=1.0)]
    requires_clarification: bool = False


class GapAssessment(BaseModel):
    """The reviewer's verdict on a gap a coding agent reported (never taken at the agent's word)."""

    model_config = ConfigDict(extra="forbid")

    gap_id: Ident
    verdict: GapVerdict
    explanation: LongText
    existing_mapping: list[ActualMapping] = Field(default_factory=list, max_length=50)
    affected_tables: list[Ident] = Field(default_factory=list, max_length=100)
    affected_subskills: list[Ident] = Field(default_factory=list, max_length=100)
    affected_tasks: list[Ident] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def _a_represented_gap_points_at_the_existing_field(self) -> "GapAssessment":
        if self.verdict is GapVerdict.ALREADY_REPRESENTED and not self.existing_mapping:
            raise ValueError("ALREADY_REPRESENTED names the existing field or relationship")
        if self.verdict is GapVerdict.GENUINE_GAP and not self.affected_tables:
            raise ValueError("a GENUINE_GAP names the tables it touches")
        return self


# --- what the model answers ---------------------------------------------------------------------


class SchemaReviewAnswer(BaseModel):
    """The reviewer model's analysis. The platform derives the record (`SchemaReview`) from it."""

    model_config = ConfigDict(extra="forbid")

    summary: LongText
    requirement_assessments: list[RequirementAssessment] = Field(
        default_factory=list, max_length=MAX_REQUIREMENTS
    )
    findings: list[SchemaFinding] = Field(default_factory=list, max_length=MAX_FINDINGS)
    gap_assessment: GapAssessment | None = None
    blocked_reason: LongText | None = (
        None  # the model cannot decide reliably (missing evidence, conflict)
    )

    @model_validator(mode="after")
    def _every_rejection_traces_to_a_requirement(self) -> "SchemaReviewAnswer":
        ids = [a.requirement_id for a in self.requirement_assessments]
        if len(set(ids)) != len(ids):
            raise ValueError("requirement ids are unique within a review")
        known = set(ids)
        if len({f.finding_id for f in self.findings}) != len(self.findings):
            raise ValueError("finding ids are unique within a review")
        for finding in self.findings:
            stray = [r for r in finding.requirement_ids if r not in known]
            if stray:
                raise ValueError(
                    f"finding {finding.finding_id} cites unknown requirement(s) {stray}"
                )
        cited = {r for f in self.findings for r in f.requirement_ids}
        for assessment in self.requirement_assessments:
            if assessment.result not in SATISFIED and assessment.requirement_id not in cited:
                raise ValueError(
                    f"{assessment.requirement_id} is {assessment.result.value} "
                    "but no finding cites it"
                )
        return self


# --- the authoritative record -------------------------------------------------------------------


class Coverage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_requirements: Annotated[int, Field(ge=0)]
    covered: Annotated[int, Field(ge=0)]
    partially_covered: Annotated[int, Field(ge=0)]
    not_covered: Annotated[int, Field(ge=0)]
    incorrectly_mapped: Annotated[int, Field(ge=0)]
    ambiguous: Annotated[int, Field(ge=0)]
    not_applicable: Annotated[int, Field(ge=0)]

    @classmethod
    def of(cls, assessments: list[RequirementAssessment]) -> "Coverage":
        count = {r: 0 for r in RequirementResult}
        for assessment in assessments:
            count[assessment.result] += 1
        return cls(
            total_requirements=len(assessments),
            covered=count[RequirementResult.COVERED],
            partially_covered=count[RequirementResult.PARTIALLY_COVERED],
            not_covered=count[RequirementResult.NOT_COVERED],
            incorrectly_mapped=count[RequirementResult.INCORRECTLY_MAPPED],
            ambiguous=count[RequirementResult.AMBIGUOUS],
            not_applicable=count[RequirementResult.NOT_APPLICABLE],
        )


class RepairInstruction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finding_id: FindingId
    table: Ident
    owner_subskill_id: Ident | None = None  # the Sub-Skill whose fragment defines the table
    instruction: LongText


class RepairRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    required: bool
    repair_instructions: list[RepairInstruction] = Field(
        default_factory=list, max_length=MAX_FINDINGS
    )
    affected_tables: list[Ident] = Field(default_factory=list, max_length=200)
    affected_subskills: list[Ident] = Field(default_factory=list, max_length=200)


class Recommendation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: RecommendationAction
    reason: LongText


class DocumentLedger(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_version_id: Ident
    units: Annotated[int, Field(ge=0)]
    accounted: Annotated[int, Field(ge=0)]


class EvidenceLedgerSummary(BaseModel):
    """Proof that all the customer evidence was read: every unit accounted for, none dropped."""

    model_config = ConfigDict(extra="forbid")

    units: Annotated[int, Field(ge=0)]
    batches: Annotated[int, Field(ge=0)]
    accounted: Annotated[int, Field(ge=0)]
    documents: list[DocumentLedger] = Field(default_factory=list, max_length=2_000)

    @property
    def complete(self) -> bool:
        return self.accounted == self.units


class SchemaReview(BaseModel):
    """One review of one exact schema version, built by the platform; validators are the rules."""

    model_config = ConfigDict(extra="forbid")

    review_id: Ident
    schema_version: Annotated[int, Field(ge=1)]
    schema_sha256: Sha256
    review_type: ReviewType
    round: Annotated[int, Field(ge=0, le=MAX_REPAIR_ROUNDS)] = 0
    status: ReviewStatus
    summary: LongText
    coverage: Coverage
    requirement_assessments: list[RequirementAssessment] = Field(
        default_factory=list, max_length=MAX_REQUIREMENTS
    )
    findings: list[SchemaFinding] = Field(default_factory=list, max_length=MAX_FINDINGS)
    repair_request: RepairRequest
    recommendation: Recommendation
    blocked_reason: LongText | None = None
    gap_assessment: GapAssessment | None = None
    previous_review_id: Ident | None = None
    regressions: list[Text] = Field(default_factory=list, max_length=MAX_FINDINGS)
    evidence_ledger: EvidenceLedgerSummary | None = None

    @model_validator(mode="after")
    def _the_decision_rules_hold(self) -> "SchemaReview":
        if self.coverage != Coverage.of(self.requirement_assessments):
            raise ValueError("coverage does not match the requirement assessments")
        if (self.gap_assessment is not None) != (
            self.review_type is ReviewType.SCHEMA_GAP_ASSESSMENT
        ):
            raise ValueError(
                "a gap assessment belongs to a SCHEMA_GAP_ASSESSMENT review, and only to it"
            )
        if self.review_type is ReviewType.INITIAL and self.round != 0:
            raise ValueError("an INITIAL review is round 0")
        match self.status:
            case ReviewStatus.APPROVED:
                unsatisfied = [
                    a.requirement_id
                    for a in self.requirement_assessments
                    if a.result not in SATISFIED
                ]
                if (
                    self.findings
                    or unsatisfied
                    or self.blocked_reason
                    or self.regressions
                    or self.repair_request.required
                    or self.recommendation.action is not RecommendationAction.APPROVE
                ):
                    raise ValueError(
                        "APPROVED needs no finding, only COVERED or NOT_APPLICABLE results, no "
                        "regression, no repair and an APPROVE recommendation"
                    )
                if self.evidence_ledger is not None and not self.evidence_ledger.complete:
                    raise ValueError("APPROVED needs every evidence unit accounted for")
                if not self.requirement_assessments and (
                    self.gap_assessment is None
                    or self.gap_assessment.verdict is not GapVerdict.ALREADY_REPRESENTED
                ):
                    raise ValueError("APPROVED needs at least one assessed requirement")
            case ReviewStatus.NEEDS_REPAIR:
                if not self.findings or not self.repair_request.required:
                    raise ValueError("NEEDS_REPAIR needs findings and a repair request")
                if not self.repair_request.repair_instructions:
                    raise ValueError("NEEDS_REPAIR needs actionable repair instructions")
                if self.recommendation.action is not RecommendationAction.REPAIR:
                    raise ValueError("NEEDS_REPAIR recommends REPAIR")
                if self.blocked_reason:
                    raise ValueError("a blocked reason belongs to a BLOCKED review")
            case ReviewStatus.BLOCKED:
                if not self.blocked_reason:
                    raise ValueError("BLOCKED states why, in plain words")
                if self.repair_request.required:
                    raise ValueError("a BLOCKED review asks for clarification, not for a repair")
                if self.recommendation.action is not RecommendationAction.ESCALATE:
                    raise ValueError("BLOCKED recommends ESCALATE")
        return self


# --- requirement extraction (stage 1) -----------------------------------------------------------


class RequirementPersistence(StrEnum):
    PERSISTENT = "PERSISTENT"
    TRANSIENT_ONLY = "TRANSIENT_ONLY"  # calculated or passed along; the schema need not keep it


class ExtractedRequirement(BaseModel):
    """A data-bearing requirement found in the evidence. The platform assigns its id."""

    model_config = ConfigDict(extra="forbid")

    text: Text
    source_references: Annotated[list[SourceReference], Field(min_length=1, max_length=50)]
    skill_id: Ident | None = None
    subskill_id: Ident | None = None
    expected_table: Ident | None = None
    expected_fields: list[Ident] = Field(default_factory=list, max_length=100)
    persistence: RequirementPersistence = RequirementPersistence.PERSISTENT
    mandatory: bool | None = None
    unique: bool | None = None
    type_hint: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = (
        None
    )
    relationships: list[Text] = Field(default_factory=list, max_length=50)


class EvidenceDisposition(StrEnum):
    REQUIREMENTS = "REQUIREMENTS"
    NO_DATA_REQUIREMENT = "NO_DATA_REQUIREMENT"


class EvidenceLedgerEntry(BaseModel):
    """What the reviewer concluded about one evidence unit it was shown."""

    model_config = ConfigDict(extra="forbid")

    evidence_id: Ident
    disposition: EvidenceDisposition
    requirement_indexes: list[Annotated[int, Field(ge=0)]] = Field(
        default_factory=list, max_length=100
    )

    @model_validator(mode="after")
    def _a_disposition_matches_its_indexes(self) -> "EvidenceLedgerEntry":
        if (self.disposition is EvidenceDisposition.REQUIREMENTS) != bool(self.requirement_indexes):
            raise ValueError("REQUIREMENTS names the requirements; NO_DATA_REQUIREMENT names none")
        return self


class RequirementExtraction(BaseModel):
    """The answer for one evidence batch: requirements, and a ledger line per unit shown."""

    model_config = ConfigDict(extra="forbid")

    requirements: list[ExtractedRequirement] = Field(
        default_factory=list, max_length=MAX_REQUIREMENTS
    )
    ledger: list[EvidenceLedgerEntry] = Field(default_factory=list, max_length=5_000)

    @model_validator(mode="after")
    def _the_ledger_is_consistent(self) -> "RequirementExtraction":
        if len({e.evidence_id for e in self.ledger}) != len(self.ledger):
            raise ValueError("an evidence id appears once in the ledger")
        for entry in self.ledger:
            if any(i >= len(self.requirements) for i in entry.requirement_indexes):
                raise ValueError(
                    f"ledger entry {entry.evidence_id} points at a requirement that does not exist"
                )
        return self


class StoredRequirement(ExtractedRequirement):
    """An extracted requirement with its stable id (same text and sources, same id)."""

    requirement_id: RequirementId

    @staticmethod
    def id_of(requirement: ExtractedRequirement) -> str:
        refs = sorted(
            f"{r.artifact_type.value}|{r.artifact_id}|{r.location}"
            for r in requirement.source_references
        )
        text = " ".join(requirement.text.lower().split())
        digest = hashlib.sha256(("\n".join([text, *refs])).encode("utf-8")).hexdigest()
        return f"REQ-{digest[:12]}"

    @model_validator(mode="after")
    def _the_id_is_the_stable_one(self) -> "StoredRequirement":
        if self.requirement_id != self.id_of(self):
            raise ValueError("requirement_id is not the stable id of this requirement")
        return self


class RequirementList(BaseModel):
    """The merged, de-duplicated requirements of a review, re-used by every later round."""

    model_config = ConfigDict(extra="forbid")

    requirements: list[StoredRequirement] = Field(default_factory=list, max_length=MAX_REQUIREMENTS)
    ledger: EvidenceLedgerSummary
    list_sha256: Sha256

    @staticmethod
    def sha_of(requirements: list[StoredRequirement]) -> str:
        return sha256_of([r.model_dump(mode="json") for r in requirements]).removeprefix("sha256:")

    @model_validator(mode="after")
    def _ids_are_unique_and_the_hash_holds(self) -> "RequirementList":
        ids = [r.requirement_id for r in self.requirements]
        if len(set(ids)) != len(ids):
            raise ValueError("requirement ids are unique")
        if self.list_sha256 != self.sha_of(self.requirements):
            raise ValueError("list_sha256 does not match the requirements")
        return self


# --- the review request and the coding-time gap -------------------------------------------------


class StructuralReport(BaseModel):
    """The deterministic check's result, passed on unchanged: the reviewer never repeats it."""

    model_config = ConfigDict(extra="forbid")

    status: GateStatus
    findings: list[GateFinding] = Field(default_factory=list, max_length=500)


class SchemaGapReport(BaseModel):
    """A coding agent's report that the approved schema lacks something. A claim, not a change."""

    model_config = ConfigDict(extra="forbid")

    event_type: Literal["SCHEMA_GAP"] = "SCHEMA_GAP"
    gap_id: Ident
    schema_version: Annotated[int, Field(ge=1)]
    task_id: Ident
    skill_id: Ident
    subskill_id: Ident
    table: Ident
    missing_field: Ident
    expected_type: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    business_reason: LongText
    requirement_references: list[Ident] = Field(default_factory=list, max_length=50)
    code_evidence: LongText
    affected_tasks: list[Ident] = Field(default_factory=list, max_length=500)


class SchemaReviewRequest(BaseModel):
    """What one review is asked to look at: versioned and traceable, by reference not by copy."""

    model_config = ConfigDict(extra="forbid")

    review_id: Ident
    review_type: ReviewType
    workflow_id: UUID
    schema_version: Annotated[int, Field(ge=1)]
    schema_sha256: Sha256
    schema_storage_key: Annotated[str, Field(min_length=1, max_length=1_024)]
    dialect: Literal["postgresql-16"] = "postgresql-16"
    structural: StructuralReport
    sow_version_id: UUID
    knowledge_version_id: UUID | None = None
    sub_skill_ids: list[Ident] = Field(default_factory=list, max_length=500)
    requirement_list_sha256: Sha256 | None = None
    previous_review_id: Ident | None = None
    round: Annotated[int, Field(ge=0, le=MAX_REPAIR_ROUNDS)] = 0
    gap: SchemaGapReport | None = None

    @model_validator(mode="after")
    def _the_type_matches_what_it_carries(self) -> "SchemaReviewRequest":
        if (self.gap is not None) != (self.review_type is ReviewType.SCHEMA_GAP_ASSESSMENT):
            raise ValueError(
                "a gap report goes with a SCHEMA_GAP_ASSESSMENT review, and only with it"
            )
        if self.review_type is ReviewType.REPAIR_RECHECK and not self.previous_review_id:
            raise ValueError("a REPAIR_RECHECK names the review it follows up")
        return self


# --- stored fragments (audit event payload) -----------------------------------------------------


class FragmentGeneration(BaseModel):
    """How a fragment was produced, for the record."""

    model_config = ConfigDict(extra="forbid")

    prompt_id: Ident
    prompt_version: Ident
    alias: Ident
    model: Ident | None = None
    round: Annotated[int, Field(ge=0, le=MAX_REPAIR_ROUNDS)] = 0
    repair: bool = False


class FragmentRef(BaseModel):
    """One Sub-Skill's accepted DDL fragment: inline when small, else a StorageBackend reference."""

    model_config = ConfigDict(extra="forbid")

    owner_subskill_id: Ident
    sha256: Sha256
    tables: Annotated[list[Ident], Field(min_length=1, max_length=200)]
    sql: str | None = None
    storage_key: Annotated[str, Field(min_length=1, max_length=1_024)] | None = None
    size: Annotated[int, Field(ge=0)]
    generation: FragmentGeneration | None = (
        None  # None for a fragment pinned from an earlier version
    )

    @model_validator(mode="after")
    def _exactly_one_home_and_the_hash_holds(self) -> "FragmentRef":
        if (self.sql is None) == (self.storage_key is None):
            raise ValueError(
                "a fragment is stored inline (sql) or by reference (storage_key), not both"
            )
        if self.sql is not None:
            data = self.sql.encode("utf-8")
            if len(data) > INLINE_FRAGMENT_BYTES:
                raise ValueError(f"an inline fragment is at most {INLINE_FRAGMENT_BYTES} bytes")
            if hashlib.sha256(data).hexdigest() != self.sha256 or len(data) != self.size:
                raise ValueError("the inline fragment does not match its sha256 and size")
        return self


class SchemaFragmentRecord(BaseModel):
    """The accepted fragments of one schema version: a repair reuses unaffected ones as they are."""

    model_config = ConfigDict(extra="forbid")

    version_id: UUID
    workflow_id: UUID
    schema_version: Annotated[int, Field(ge=1)]
    schema_sha256: Sha256
    base_sha256: Sha256 | None = None  # the FDE's uploaded base, verbatim, when there is one
    fragments: list[FragmentRef] = Field(default_factory=list, max_length=500)
    record_sha256: Sha256

    @staticmethod
    def sha_of(fragments: list[FragmentRef], schema_sha256: str, base_sha256: str | None) -> str:
        body = [
            {"owner": f.owner_subskill_id, "sha256": f.sha256, "tables": sorted(f.tables)}
            for f in sorted(fragments, key=lambda f: f.owner_subskill_id)
        ]
        digest = sha256_of({"fragments": body, "schema": schema_sha256, "base": base_sha256})
        return digest.removeprefix("sha256:")

    @model_validator(mode="after")
    def _owners_and_tables_are_unique_and_the_hash_holds(self) -> "SchemaFragmentRecord":
        owners = [f.owner_subskill_id for f in self.fragments]
        if len(set(owners)) != len(owners):
            raise ValueError("a Sub-Skill owns one fragment")
        tables = [t for f in self.fragments for t in f.tables]
        if len(set(tables)) != len(tables):
            raise ValueError("a table is defined by exactly one fragment")
        if self.record_sha256 != self.sha_of(self.fragments, self.schema_sha256, self.base_sha256):
            raise ValueError("record_sha256 does not match the fragments")
        return self


# --- the sample-data check (step 7) -------------------------------------------------------------

SmokeValue = str | int | float | bool | None


class SmokeRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table: Ident
    values: Annotated[dict[Ident, SmokeValue], Field(min_length=1, max_length=200)]


class SmokeQuery(BaseModel):
    """One read a Sub-Skill needs. The harness accepts only a single plain SELECT."""

    model_config = ConfigDict(extra="forbid")

    purpose: Text
    sql: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4_000)]
    must_return_rows: bool = True
    requirement_ids: Annotated[list[RequirementId], Field(min_length=1, max_length=50)]


class SmokeReject(BaseModel):
    """A write the schema must refuse (a missing mandatory field, a duplicate key)."""

    model_config = ConfigDict(extra="forbid")

    purpose: Text
    sql: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4_000)]
    requirement_ids: Annotated[list[RequirementId], Field(min_length=1, max_length=50)]


class SmokePlan(BaseModel):
    """Sample rows and reads for one Sub-Skill, validated by a deterministic harness first."""

    model_config = ConfigDict(extra="forbid")

    subskill_id: Ident
    rows: list[SmokeRow] = Field(default_factory=list, max_length=200)
    queries: Annotated[list[SmokeQuery], Field(min_length=1, max_length=20)]
    rejects: list[SmokeReject] = Field(default_factory=list, max_length=20)


# --- generated files ----------------------------------------------------------------------------


def schemas() -> dict[str, dict[str, Any]]:
    """File stem -> JSON Schema, for the committed files under `schemas/schema_review/`."""
    roots: dict[str, type[BaseModel]] = {
        "review": SchemaReview,
        "answer": SchemaReviewAnswer,
        "request": SchemaReviewRequest,
        "extraction": RequirementExtraction,
        "requirements": RequirementList,
        "gap_report": SchemaGapReport,
        "fragments": SchemaFragmentRecord,
        "smoke_plan": SmokePlan,
    }
    return {stem: contract_schema(model, f"schema_review/{stem}") for stem, model in roots.items()}
