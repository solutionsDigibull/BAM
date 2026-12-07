"""The schema review contracts enforce their own decision rules.

The reviewer model answers only an analysis (`SchemaReviewAnswer`). The platform builds the record
(`SchemaReview`), and the record cannot be constructed if it breaks a rule: a model can never
approve a schema by claiming to, and an approved record can never hide a finding or an
unaccounted evidence unit.
"""

import hashlib
import uuid
from typing import Any

import pytest
from pydantic import ValidationError
from sbam_contracts.build_dashboard import GateStatus
from sbam_contracts.schema_review import (
    ActualMapping,
    ArtifactType,
    Coverage,
    EvidenceDisposition,
    EvidenceLedgerEntry,
    EvidenceLedgerSummary,
    ExtractedRequirement,
    FindingCategory,
    FragmentRef,
    GapAssessment,
    GapVerdict,
    ProposedAction,
    ProposedChange,
    Recommendation,
    RecommendationAction,
    RepairInstruction,
    RepairRequest,
    RequirementAssessment,
    RequirementExtraction,
    RequirementList,
    RequirementResult,
    ReviewSeverity,
    ReviewStatus,
    ReviewType,
    SchemaFinding,
    SchemaFragmentRecord,
    SchemaGapReport,
    SchemaReview,
    SchemaReviewAnswer,
    SchemaReviewRequest,
    SmokePlan,
    SmokeQuery,
    SourceReference,
    StoredRequirement,
    StructuralReport,
    schemas,
)

SHA = "ab" * 32
SOURCE = SourceReference(artifact_type=ArtifactType.SOW, artifact_id="sow-1", location="section 4")


def req_id(text: str = "Store the quantity of every BOM line") -> str:
    return StoredRequirement.id_of(ExtractedRequirement(text=text, source_references=[SOURCE]))


def assessment(
    result: RequirementResult = RequirementResult.COVERED, text: str = "Store the quantity"
) -> RequirementAssessment:
    mapped = result in {
        RequirementResult.COVERED,
        RequirementResult.PARTIALLY_COVERED,
        RequirementResult.INCORRECTLY_MAPPED,
    }
    return RequirementAssessment(
        requirement_id=req_id(text),
        requirement=text,
        source_references=[SOURCE],
        expected_table="bom_lines",
        expected_fields=["quantity"],
        actual_mapping=(
            [ActualMapping(table="bom_lines", field="quantity", actual_type="integer")]
            if mapped
            else []
        ),
        result=result,
        explanation="checked against the schema",
    )


def finding(text: str = "Store the quantity", finding_id: str = "SCHEMA-001") -> SchemaFinding:
    return SchemaFinding(
        finding_id=finding_id,
        category=FindingCategory.MISSING_FIELD,
        severity=ReviewSeverity.HIGH,
        title="quantity is missing",
        description="bom_lines has no quantity",
        expected_state="bom_lines.quantity integer not null",
        actual_state="no such column",
        proposed_change=ProposedChange(
            action=ProposedAction.ADD_FIELD,
            table="bom_lines",
            field="quantity",
            suggested_type="integer",
            details="add the column",
        ),
        requirement_ids=[req_id(text)],
        confidence=0.9,
    )


def record(**overrides: Any) -> dict[str, Any]:
    """The fields of an APPROVED review of one covered requirement."""
    assessments = [assessment()]
    base: dict[str, Any] = {
        "review_id": "rev-1",
        "schema_version": 3,
        "schema_sha256": SHA,
        "review_type": ReviewType.INITIAL,
        "status": ReviewStatus.APPROVED,
        "summary": "the schema holds what the business needs",
        "coverage": Coverage.of(assessments),
        "requirement_assessments": assessments,
        "findings": [],
        "repair_request": RepairRequest(required=False),
        "recommendation": Recommendation(action=RecommendationAction.APPROVE, reason="all covered"),
    }
    base.update(overrides)
    return base


def needs_repair() -> dict[str, Any]:
    assessments = [assessment(RequirementResult.NOT_COVERED)]
    return record(
        status=ReviewStatus.NEEDS_REPAIR,
        coverage=Coverage.of(assessments),
        requirement_assessments=assessments,
        findings=[finding()],
        repair_request=RepairRequest(
            required=True,
            repair_instructions=[
                RepairInstruction(
                    finding_id="SCHEMA-001", table="bom_lines", instruction="add quantity"
                )
            ],
            affected_tables=["bom_lines"],
        ),
        recommendation=Recommendation(
            action=RecommendationAction.REPAIR, reason="a field is missing"
        ),
    )


# --- the record's decision rules ----------------------------------------------------------------


def test_sr_t01_a_fully_covered_review_is_approved() -> None:
    review = SchemaReview(**record())
    assert review.status is ReviewStatus.APPROVED and review.coverage.covered == 1


def test_sr_t02_coverage_must_match_the_assessments() -> None:
    wrong = Coverage.of([assessment()]).model_copy(update={"covered": 5, "total_requirements": 5})
    with pytest.raises(ValidationError, match="coverage does not match"):
        SchemaReview(**record(coverage=wrong))


def test_sr_t03_approved_cannot_carry_a_finding_or_an_unsatisfied_requirement() -> None:
    with pytest.raises(ValidationError, match="APPROVED needs no finding"):
        SchemaReview(**record(findings=[finding()]))
    partial = [assessment(RequirementResult.PARTIALLY_COVERED)]
    with pytest.raises(ValidationError, match="APPROVED needs no finding"):
        SchemaReview(**record(requirement_assessments=partial, coverage=Coverage.of(partial)))
    with pytest.raises(ValidationError, match="APPROVED needs no finding"):
        SchemaReview(**record(regressions=["REQ-aaaaaaaaaaaa was covered and no longer is"]))


def test_sr_t04_approved_needs_the_evidence_fully_accounted_for() -> None:
    gap = EvidenceLedgerSummary(units=10, batches=2, accounted=9)
    with pytest.raises(ValidationError, match="every evidence unit"):
        SchemaReview(**record(evidence_ledger=gap))
    done = EvidenceLedgerSummary(units=10, batches=2, accounted=10)
    assert SchemaReview(**record(evidence_ledger=done)).evidence_ledger == done


def test_sr_t05_approved_needs_at_least_one_assessed_requirement() -> None:
    with pytest.raises(ValidationError, match="at least one assessed requirement"):
        SchemaReview(**record(requirement_assessments=[], coverage=Coverage.of([])))


def test_sr_t06_needs_repair_requires_findings_instructions_and_a_repair_recommendation() -> None:
    assert SchemaReview(**needs_repair()).status is ReviewStatus.NEEDS_REPAIR
    broken_cases: list[dict[str, Any]] = [
        {"findings": []},
        {"repair_request": RepairRequest(required=False)},
        {"repair_request": RepairRequest(required=True)},
        {"recommendation": Recommendation(action=RecommendationAction.APPROVE, reason="x")},
    ]
    for broken in broken_cases:
        with pytest.raises(ValidationError):
            SchemaReview(**{**needs_repair(), **broken})


def test_sr_t07_blocked_states_why_asks_no_repair_and_escalates() -> None:
    blocked = record(
        status=ReviewStatus.BLOCKED,
        blocked_reason="the SOW and the customer file define 'price' differently",
        recommendation=Recommendation(
            action=RecommendationAction.ESCALATE, reason="needs a person"
        ),
    )
    assert SchemaReview(**blocked).blocked_reason
    broken_cases: list[dict[str, Any]] = [
        {"blocked_reason": None},
        {"repair_request": RepairRequest(required=True)},
        {"recommendation": Recommendation(action=RecommendationAction.REPAIR, reason="x")},
    ]
    for broken in broken_cases:
        with pytest.raises(ValidationError):
            SchemaReview(**{**blocked, **broken})


def test_sr_t08_a_gap_assessment_belongs_only_to_a_gap_review() -> None:
    gap = GapAssessment(
        gap_id="GAP-1",
        verdict=GapVerdict.ALREADY_REPRESENTED,
        explanation="the field exists as bom_lines.qty",
        existing_mapping=[ActualMapping(table="bom_lines", field="qty")],
    )
    with pytest.raises(ValidationError, match="gap assessment belongs"):
        SchemaReview(**record(gap_assessment=gap))
    ok = SchemaReview(
        **record(review_type=ReviewType.SCHEMA_GAP_ASSESSMENT, round=1, gap_assessment=gap)
    )
    assert ok.gap_assessment is gap
    with pytest.raises(ValidationError, match="gap assessment belongs"):
        SchemaReview(**record(review_type=ReviewType.SCHEMA_GAP_ASSESSMENT))


def test_sr_t09_an_initial_review_is_round_zero_and_rounds_are_capped_at_two() -> None:
    with pytest.raises(ValidationError, match="INITIAL review is round 0"):
        SchemaReview(**record(round=1))
    with pytest.raises(ValidationError):
        SchemaReview(**record(review_type=ReviewType.REPAIR_RECHECK, round=3))


# --- what the model may answer ------------------------------------------------------------------


def test_sr_t10_the_answer_has_no_status_or_recommendation_to_claim_approval_with() -> None:
    props = schemas()["answer"]["properties"]
    assert not {"status", "recommendation", "coverage", "repair_request"} & set(props)
    with pytest.raises(ValidationError):
        SchemaReviewAnswer(summary="fine", status="APPROVED")  # type: ignore[call-arg]


def test_sr_t11_a_finding_must_cite_known_requirements_and_every_failure_needs_a_finding() -> None:
    gone = finding("Some other requirement")
    with pytest.raises(ValidationError, match="unknown requirement"):
        SchemaReviewAnswer(
            summary="s",
            requirement_assessments=[assessment(RequirementResult.NOT_COVERED)],
            findings=[gone],
        )
    with pytest.raises(ValidationError, match="no finding cites it"):
        SchemaReviewAnswer(
            summary="s", requirement_assessments=[assessment(RequirementResult.NOT_COVERED)]
        )
    ok = SchemaReviewAnswer(
        summary="s",
        requirement_assessments=[assessment(RequirementResult.NOT_COVERED)],
        findings=[finding()],
    )
    assert ok.findings[0].requirement_ids == [req_id("Store the quantity")]


def test_sr_t12_duplicate_ids_are_refused() -> None:
    with pytest.raises(ValidationError, match="requirement ids are unique"):
        SchemaReviewAnswer(summary="s", requirement_assessments=[assessment(), assessment()])


def test_sr_t13_a_positive_result_must_say_where_the_schema_keeps_it() -> None:
    with pytest.raises(ValidationError, match="must name where"):
        RequirementAssessment(
            **{**assessment().model_dump(), "actual_mapping": []}  # COVERED, nothing mapped
        )


def test_sr_t14_a_proposed_change_names_what_it_changes() -> None:
    with pytest.raises(ValidationError, match="names a table and a field"):
        ProposedChange(action=ProposedAction.ADD_FIELD, table="bom_lines", details="add it")
    with pytest.raises(ValidationError, match="names a table"):
        ProposedChange(action=ProposedAction.ADD_TABLE, details="add it")
    assert ProposedChange(action=ProposedAction.OTHER, details="ask the customer").table is None


def test_sr_t15_a_gap_verdict_carries_its_proof() -> None:
    with pytest.raises(ValidationError, match="existing field"):
        GapAssessment(gap_id="G", verdict=GapVerdict.ALREADY_REPRESENTED, explanation="it exists")
    with pytest.raises(ValidationError, match="names the tables"):
        GapAssessment(gap_id="G", verdict=GapVerdict.GENUINE_GAP, explanation="really missing")
    assert GapAssessment(
        gap_id="G", verdict=GapVerdict.GENUINE_GAP, explanation="x", affected_tables=["t"]
    ).affected_tables == ["t"]


# --- requirement extraction and stable ids ------------------------------------------------------


def stored(text: str) -> StoredRequirement:
    plain = ExtractedRequirement(text=text, source_references=[SOURCE])
    return StoredRequirement(**plain.model_dump(), requirement_id=StoredRequirement.id_of(plain))


def test_sr_t16_a_requirement_id_is_stable_and_cannot_be_chosen() -> None:
    a = ExtractedRequirement(text="Store the  quantity", source_references=[SOURCE])
    b = ExtractedRequirement(text="store the quantity", source_references=[SOURCE])
    other = ExtractedRequirement(text="Store the price", source_references=[SOURCE])
    assert (
        StoredRequirement.id_of(a) == StoredRequirement.id_of(b) != StoredRequirement.id_of(other)
    )
    with pytest.raises(ValidationError, match="not the stable id"):
        StoredRequirement(**a.model_dump(), requirement_id="REQ-000000000000")


def test_sr_t17_the_requirement_list_checks_its_hash_and_its_ids() -> None:
    reqs = [stored("Store the quantity"), stored("Store the price")]
    ledger = EvidenceLedgerSummary(units=2, batches=1, accounted=2)
    good = RequirementList(
        requirements=reqs, ledger=ledger, list_sha256=RequirementList.sha_of(reqs)
    )
    assert len(good.requirements) == 2
    with pytest.raises(ValidationError, match="list_sha256"):
        RequirementList(requirements=reqs, ledger=ledger, list_sha256=SHA)
    with pytest.raises(ValidationError, match="ids are unique"):
        RequirementList(
            requirements=[reqs[0], reqs[0]],
            ledger=ledger,
            list_sha256=RequirementList.sha_of([reqs[0], reqs[0]]),
        )


def test_sr_t18_the_evidence_ledger_matches_its_requirements() -> None:
    with pytest.raises(ValidationError, match="names the requirements"):
        EvidenceLedgerEntry(evidence_id="c1", disposition=EvidenceDisposition.REQUIREMENTS)
    with pytest.raises(ValidationError, match="names none"):
        EvidenceLedgerEntry(
            evidence_id="c1",
            disposition=EvidenceDisposition.NO_DATA_REQUIREMENT,
            requirement_indexes=[0],
        )
    requirement = ExtractedRequirement(text="Store the quantity", source_references=[SOURCE])
    entry = EvidenceLedgerEntry(
        evidence_id="c1", disposition=EvidenceDisposition.REQUIREMENTS, requirement_indexes=[3]
    )
    with pytest.raises(ValidationError, match="does not exist"):
        RequirementExtraction(requirements=[requirement], ledger=[entry])
    with pytest.raises(ValidationError, match="appears once"):
        RequirementExtraction(
            requirements=[requirement],
            ledger=[
                EvidenceLedgerEntry(
                    evidence_id="c1", disposition=EvidenceDisposition.NO_DATA_REQUIREMENT
                ),
                EvidenceLedgerEntry(
                    evidence_id="c1", disposition=EvidenceDisposition.NO_DATA_REQUIREMENT
                ),
            ],
        )


# --- the request, the gap report and the fragments ----------------------------------------------


def request(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "review_id": "rev-1",
        "review_type": ReviewType.INITIAL,
        "workflow_id": uuid.uuid4(),
        "schema_version": 2,
        "schema_sha256": SHA,
        "schema_storage_key": "t/p/w/code/abc",
        "structural": StructuralReport(status=GateStatus.PASSED),
        "sow_version_id": uuid.uuid4(),
    }
    base.update(overrides)
    return base


def gap_report() -> SchemaGapReport:
    return SchemaGapReport(
        gap_id="GAP-1",
        schema_version=2,
        task_id="task-9",
        skill_id="MS01",
        subskill_id="MS01.1",
        table="bom_lines",
        missing_field="currency",
        expected_type="char(3)",
        business_reason="prices are quoted in several currencies",
        code_evidence="pkg_action_main.py reads bom_lines.currency",
    )


def test_sr_t19_the_request_type_matches_what_it_carries() -> None:
    assert SchemaReviewRequest(**request()).dialect == "postgresql-16"
    with pytest.raises(ValidationError, match="gap report goes with"):
        SchemaReviewRequest(**request(gap=gap_report()))
    with pytest.raises(ValidationError, match="gap report goes with"):
        SchemaReviewRequest(**request(review_type=ReviewType.SCHEMA_GAP_ASSESSMENT))
    with pytest.raises(ValidationError, match="names the review it follows"):
        SchemaReviewRequest(**request(review_type=ReviewType.REPAIR_RECHECK))
    ok = SchemaReviewRequest(
        **request(review_type=ReviewType.SCHEMA_GAP_ASSESSMENT, gap=gap_report(), round=1)
    )
    assert ok.gap is not None and ok.gap.event_type == "SCHEMA_GAP"


def test_sr_t20_a_gap_report_is_a_claim_with_a_fixed_event_type() -> None:
    assert gap_report().event_type == "SCHEMA_GAP"
    with pytest.raises(ValidationError):
        SchemaGapReport(**{**gap_report().model_dump(), "event_type": "SCHEMA_CHANGE"})


def fragment(owner: str, sql: str, tables: list[str]) -> FragmentRef:
    data = sql.encode("utf-8")
    return FragmentRef(
        owner_subskill_id=owner,
        sha256=hashlib.sha256(data).hexdigest(),
        tables=tables,
        sql=sql,
        size=len(data),
    )


def test_sr_t21_a_fragment_is_inline_or_by_reference_and_its_hash_holds() -> None:
    inline = fragment("MS01.1", "CREATE TABLE a (id int);", ["a"])
    assert inline.storage_key is None
    with pytest.raises(ValidationError, match="not both"):
        FragmentRef(**{**inline.model_dump(), "storage_key": "k"})
    with pytest.raises(ValidationError, match="not both"):
        FragmentRef(**{**inline.model_dump(), "sql": None})
    with pytest.raises(ValidationError, match="does not match its sha256"):
        FragmentRef(**{**inline.model_dump(), "sha256": SHA})
    ref = FragmentRef(
        owner_subskill_id="MS01.2", sha256=SHA, tables=["b"], storage_key="k", size=70_000
    )
    assert ref.sql is None
    with pytest.raises(ValidationError, match="at most"):
        fragment("MS01.3", "x" * 70_000, ["c"])


def test_sr_t22_a_fragment_record_has_one_owner_per_fragment_one_definition_per_table() -> None:
    a = fragment("MS01.1", "CREATE TABLE a (id int);", ["a"])
    b = fragment("MS01.2", "CREATE TABLE b (id int);", ["b"])

    def make(fragments: list[FragmentRef]) -> SchemaFragmentRecord:
        return SchemaFragmentRecord(
            version_id=uuid.uuid4(),
            workflow_id=uuid.uuid4(),
            schema_version=1,
            schema_sha256=SHA,
            fragments=fragments,
            record_sha256=SchemaFragmentRecord.sha_of(fragments, SHA, None),
        )

    assert len(make([a, b]).fragments) == 2
    assert make([b, a]).record_sha256 == make([a, b]).record_sha256  # order does not matter
    with pytest.raises(ValidationError, match="owns one fragment"):
        make([a, fragment("MS01.1", "CREATE TABLE c (id int);", ["c"])])
    with pytest.raises(ValidationError, match="exactly one fragment"):
        make([a, fragment("MS01.2", "CREATE TABLE a (id int);", ["a"])])
    with pytest.raises(ValidationError, match="record_sha256"):
        SchemaFragmentRecord(
            version_id=uuid.uuid4(),
            workflow_id=uuid.uuid4(),
            schema_version=1,
            schema_sha256=SHA,
            fragments=[a],
            record_sha256=SHA,
        )


def test_sr_t23_a_smoke_plan_needs_a_query_and_scalar_values() -> None:
    query = SmokeQuery(purpose="read the BOM", sql="SELECT 1", requirement_ids=[req_id()])
    plan = SmokePlan(subskill_id="MS01.1", queries=[query])
    assert plan.rows == [] and plan.rejects == []
    with pytest.raises(ValidationError):
        SmokePlan(subskill_id="MS01.1", queries=[])
    with pytest.raises(ValidationError):
        SmokePlan(
            subskill_id="MS01.1",
            queries=[query],
            rows=[{"table": "t", "values": {"c": {"nested": 1}}}],  # type: ignore[list-item]
        )


def test_sr_t24_every_schema_forbids_extra_keys() -> None:
    for stem, schema in schemas().items():
        assert schema["additionalProperties"] is False, stem
