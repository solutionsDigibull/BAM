"""SOW API contracts (TD §8.7, issue E6.3): versions, save, diff, regenerate, and the TipTap shape.

The editor's document (`content_tiptap`) is TipTap JSON in an SBAM-defined shape (ADR 0019), which
the server converts to and from `SowDocument`:

    doc
      sowSection {section_id}           x 9, in `SECTIONS` order, template-locked
        heading {level: 2}              the section's title from `SECTION_TITLES`, unchanged
        sowField {field}                one per field of the section (not `citations`)
        sowItem {id, module_id?}        modules and features only: one per module / feature
          heading {level: 3}            the item's `name`
          sowField {field}              its other fields
          sowCitations                  its citations
        sowCitations                    the section's citations (not on modules / features)
          citation {okf_ref_id, document_version_id, location}

A `sowField` holds its value as: paragraphs (text and number fields; paragraphs join with a line
break), a `bulletList` of `listItem > paragraph` (lists of text), nested `sowField`s (an object,
e.g. `bound`, `tools`) or `sowRecord` nodes of nested `sowField`s (a list of objects, `roles`).
Text marks (bold, italic, ...) are kept in `content_tiptap` only; `structured` holds plain text.
Ids, module ids and citations are node attributes, so typing in the editor cannot change them.
"""

import re
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sbam_contracts._jsonschema import contract_schema
from sbam_contracts.runs import RunInput
from sbam_contracts.sow import SECTIONS
from sbam_contracts.sow_clarify import MAX_QUESTIONS, ClarifyAnswer

MAX_TIPTAP_BYTES: Final = 2 * 1024 * 1024  # compact JSON of content_tiptap; more is 413
MAX_HINT_CHARS: Final = 2000
MAX_ANSWER_CHARS: Final = 2000  # one clarification answer, the FDE's own words
MAX_ANSWER_QUESTION_CHARS: Final = 400  # the question text echoed back with it (as asked)
SOW_REGENERATE: Final = "SowRegenerate"  # workflow type of POST P/sow/regenerate from SOW_REVIEW
SOW_EXPORT: Final = "SowExport"  # workflow type of GET P/sow/versions/{v}/export (E6.4)
SOW_CLARIFY: Final = "SowClarify"  # workflow type of GET P/sow/clarifications (pre-SOW questions)
EXPORT_TEMPLATE: Final = "1.0.0"  # bump when the layout changes: cached exports are keyed by it

SECTION_TITLES: Final[dict[str, str]] = {
    "overview": "Overview",
    "users_authority": "Users and authority",
    "scope": "Scope",
    "modules": "Modules",
    "features": "Features",
    "data_integrations": "Data and integrations",
    "rules_constraints": "Rules and constraints",
    "deliverables_acceptance": "Deliverables and acceptance",
    "assumptions_open_points": "Assumptions and open points",
}
if tuple(SECTION_TITLES) != SECTIONS:  # pragma: no cover - a guard for whoever edits SECTIONS
    raise RuntimeError("SECTION_TITLES must follow SECTIONS")


def sow_export_workflow_id(sow_version_id: UUID, fmt: "ExportFormat") -> str:
    """One render per version and format at a time: a second request joins the running one."""
    return f"sow-export-{sow_version_id}-{fmt.value}"


def sow_clarify_workflow_id(knowledge_version_id: UUID) -> str:
    """One question run per knowledge version at a time: a second request joins the running one."""
    return f"sow-clarify-{knowledge_version_id}"


def sow_workflow_id(project_id: UUID) -> str:
    """One regeneration at a time per project (Temporal's FAIL conflict policy)."""
    return f"sow-{project_id}"


MAX_REASON_CHARS: Final = 500  # why a scope change was started (E7.2)


class _Dto(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TipTapMark(BaseModel):
    model_config = ConfigDict(extra="allow")

    type: Annotated[str, Field(min_length=1, max_length=64)]
    attrs: dict[str, Any] | None = None


class TipTapNode(BaseModel):
    """Any TipTap node. The SOW shape (module docstring) is checked by the server on save."""

    model_config = ConfigDict(extra="allow")

    type: Annotated[str, Field(min_length=1, max_length=64)]
    attrs: dict[str, Any] | None = None
    content: list["TipTapNode"] | None = None
    text: str | None = None
    marks: list[TipTapMark] | None = None


class SowVersionStatus(StrEnum):
    GENERATED = "GENERATED"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"
    SUPERSEDED = "SUPERSEDED"
    GENERATION_FAILED = "GENERATION_FAILED"


class SowVersionSource(StrEnum):
    GENERATED = "GENERATED"
    EDITED = "EDITED"


class SowVerification(_Dto):
    """How much of a generated SOW was checked (DF-30). Staged generation rewrites each module's
    features in a second call; a module whose answer kept failing its checks keeps the first pass's
    draft features, which nobody checked, and when the merged document fails its final check the
    first pass's SOW is used as it is. The FDE sees a warning; approval is not blocked."""

    unverified_modules: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list)
    first_pass_used: bool = False  # the merged document failed its check: the first pass is shown

    @property
    def partial(self) -> bool:
        return bool(self.unverified_modules) or self.first_pass_used


class SowVersionSummary(_Dto):
    id: UUID
    version: Annotated[int, Field(ge=1)]
    status: SowVersionStatus
    source: SowVersionSource
    sha256: str | None = None  # None for a version whose generation failed
    parent_version: int | None = None
    knowledge_version_id: UUID
    error_reason: str | None = None
    author: str | None = None  # the FDE who saved it; None for SBAM's generations
    created_at: datetime
    approved_by: str | None = None  # the FDE who approved it (#1200); None until approved
    approved_at: datetime | None = None
    # DF-30: what the generation could not check; None for FDE-saved versions and older generations
    verification: SowVerification | None = None


class SowVersionList(_Dto):
    items: list[SowVersionSummary]  # newest first


class SowCitationRef(_Dto):
    """A citation with where it sits in the document (`features.0`, `scope`, ...)."""

    path: str
    kind: Literal["okf", "fde"] = "okf"
    okf_ref_id: str | None = None  # None for an FDE-authored citation
    document_version_id: UUID | None = None
    location: dict[str, Any] = Field(default_factory=dict)
    author: str | None = None  # FDE-authored only
    date: str | None = None
    note: str | None = None


class SowVersionDetail(SowVersionSummary):
    content_tiptap: TipTapNode | None = None
    structured: dict[str, Any] | None = None  # SowDocument
    citations: list[SowCitationRef] = Field(default_factory=list)


MAX_CITATION_PASSAGE: Final = 4000
MAX_SOURCES_CHANGED: Final = 50


class SowCitationDetail(_Dto):
    """What a citation points at (E6.5 citation panel), read from the version's OKF bundle."""

    okf_ref_id: str
    kind: Literal["chunk", "entity"]
    document_version_id: UUID
    title: str | None = None  # None: the document was deleted ("source deleted")
    location: dict[str, Any]
    passage: str  # at most MAX_CITATION_PASSAGE characters; `truncated` says if it was cut
    truncated: bool = False
    source_available: bool  # GET .../source serves the document's text


class SowApproveRequest(_Dto):
    """POST P/sow/versions/{v}/approve (E7.1): the hash of the version the FDE reviewed."""

    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class SowApproval(_Dto):
    version: Annotated[int, Field(ge=1)]
    status: SowVersionStatus
    is_locked: bool
    approved_at: datetime
    approved_by: str
    sha256: str


class SowOverview(_Dto):
    sow_id: UUID
    current: SowVersionSummary | None = None
    approved: SowVersionSummary | None = None
    etag: str  # the If-Match a save must send
    # Documents the CURRENT version was grounded on that are deleted or purged now (at most
    # MAX_SOURCES_CHANGED ids). Informational: approval refuses with SOW_STALE for the same reason.
    sources_changed: Annotated[list[UUID], Field(max_length=MAX_SOURCES_CHANGED)] = Field(
        default_factory=list
    )


class SowSaveRequest(_Dto):
    content_tiptap: TipTapNode
    base_version: Annotated[int, Field(ge=1)]


class SowRegenerateRequest(_Dto):
    hint: Annotated[str | None, Field(max_length=MAX_HINT_CHARS)] = None
    # The FDE's replies to GET P/sow/clarifications. Refused (never dropped) where they cannot be
    # used: see `sow/regenerate.py`.
    answers: Annotated[list[ClarifyAnswer] | None, Field(max_length=MAX_QUESTIONS)] = None

    @field_validator("answers")
    @classmethod
    def _answers_are_bounded(
        cls, answers: list[ClarifyAnswer] | None
    ) -> list[ClarifyAnswer] | None:
        if answers is None:
            return None
        ids = [a.id for a in answers]
        if len(set(ids)) != len(ids):
            raise ValueError("answers: one answer per question id")
        for a in answers:
            if not re.fullmatch(r"Q\d{1,2}", a.id):
                raise ValueError(f"answers: {a.id!r} is not a question id")
            if not a.answer.strip() or len(a.answer) > MAX_ANSWER_CHARS:
                raise ValueError(f"answers: {a.id} needs 1-{MAX_ANSWER_CHARS} characters")
            if len(a.question) > MAX_ANSWER_QUESTION_CHARS:
                raise ValueError(f"answers: {a.id} question is too long")
        return answers


class SectionChange(StrEnum):
    ADDED = "ADDED"
    REMOVED = "REMOVED"
    MODIFIED = "MODIFIED"
    UNCHANGED = "UNCHANGED"


class SowDiffItem(_Dto):
    """A changed module / feature (by id) or, in other sections, a changed field (by name)."""

    id: str
    change: SectionChange


class SowSectionDiff(_Dto):
    section_id: Literal[
        "overview",
        "users_authority",
        "scope",
        "modules",
        "features",
        "data_integrations",
        "rules_constraints",
        "deliverables_acceptance",
        "assumptions_open_points",
    ]
    change: SectionChange
    items: list[SowDiffItem] = Field(default_factory=list)


class SowDiff(_Dto):
    version: int
    other: int
    sections: list[SowSectionDiff]  # all nine, in `SECTIONS` order


class SowNewVersionRequest(_Dto):
    """`POST P/sow/new-version` (E7.2): start a scope change from the approved version. The
    answer is the new IN_REVIEW draft (`SowVersionSummary`), a copy of the approved content."""

    reason: Annotated[str, Field(min_length=1, max_length=MAX_REASON_CHARS)]


class SowRevertRequest(_Dto):
    """`POST P/sow/revert`: drop the open draft and go back to the approved version. The draft
    becomes SUPERSEDED (it stays in the history), the project returns to WORKFLOW_CREATED and the
    current version is the approved one again. The answer is the approved `SowVersionSummary`."""

    reason: Annotated[str, Field(min_length=1, max_length=MAX_REASON_CHARS)] | None = None


class SowImpactMacroSkill(_Dto):
    """A Macro Skill of the current Workflow whose SOW sections changed."""

    macro_category: str
    reason: str  # the changed ids, e.g. "M-QUOTING MODIFIED"


class SowImpactSubSkill(_Dto):
    """A Sub-Skill that cites a changed or removed feature: it is invalidated and rebuilt."""

    skill_id: str
    reason: str  # e.g. "F-QUOTING-1 MODIFIED"


class SowImpact(_Dto):
    """`GET P/sow/versions/{v}/impact` (E7.2): what approving draft `version` would invalidate in
    the Workflow of the approved `base_version`. Computed on the server only; the same function
    runs at approval and its result is stored (`sow_impacts`), so the preview is what happens.
    Sub-Skills not listed keep their state (`reused_sub_skills_count`). `added_modules` will get
    new Macro Skills."""

    version: int
    base_version: int
    changed_sections: list[SowSectionDiff]  # only the changed ones, in `SECTIONS` order
    affected_macro_skills: list[SowImpactMacroSkill]
    affected_sub_skills: list[SowImpactSubSkill]
    added_modules: list[str]
    reused_sub_skills_count: Annotated[int, Field(ge=0)]


class ExportFormat(StrEnum):
    PDF = "pdf"
    DOCX = "docx"
    MD = "md"


class SowExportInput(RunInput):
    """`export_sow`'s input: ids only; the worker reads the version itself."""

    sow_version_id: Annotated[UUID, Field(strict=False)]
    format: ExportFormat


class SowExportResult(_Dto):
    storage_key: str
    sha256: str  # of the exported file
    size: int


def schemas() -> dict[str, dict[str, Any]]:
    """File stem -> JSON Schema, for the committed files under `schemas/sow/`."""
    return {
        "overview": contract_schema(SowOverview, "sow/overview"),
        "version_list": contract_schema(SowVersionList, "sow/version_list"),
        "version_detail": contract_schema(SowVersionDetail, "sow/version_detail"),
        "save_request": contract_schema(SowSaveRequest, "sow/save_request"),
        "diff": contract_schema(SowDiff, "sow/diff"),
        "regenerate_request": contract_schema(SowRegenerateRequest, "sow/regenerate_request"),
        "approve_request": contract_schema(SowApproveRequest, "sow/approve_request"),
        "approval": contract_schema(SowApproval, "sow/approval"),
        "citation_detail": contract_schema(SowCitationDetail, "sow/citation_detail"),
        "new_version_request": contract_schema(SowNewVersionRequest, "sow/new_version_request"),
        "revert_request": contract_schema(SowRevertRequest, "sow/revert_request"),
        "impact": contract_schema(SowImpact, "sow/impact"),
    }
