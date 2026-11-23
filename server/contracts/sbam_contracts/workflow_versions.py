"""Workflow versions MAJOR.0.PATCH and the patch route (#132, E14.4, TD §11.4, ADR 0037).

- `GET W/versions` -> `WorkflowVersionList`: every frozen version of the Workflow, newest first. A
  frozen row is never edited, so `superseded` is derived: a newer version of the same Workflow
  (a patch) or of a later Workflow (a newer approved SOW) exists.
- `POST W/sub-skills/{sub_skill_id}/new-version` -> 202 `NewVersionStarted`: the FDE opens the next
  PATCH of a FROZEN Sub-Skill (409 `NOT_FROZEN` for any other state). The frozen files stay.
- `GET W/certification` -> `CertificationTree` (#134, E14.6): the Workflow -> Macro -> Sub-Skill
  tree with each node's state and certificate (server hashes only), the reuse marker and the
  children still pending.
- `GET W/versions/{v}` -> `WorkflowVersionDetail`: one frozen version with its Sub-Skills and its
  lineage (documents -> knowledge version -> SOW version -> Workflow version -> export).
- `GET W/versions/{v}/diff/{other}` -> `VersionDiff`: the Sub-Skills whose code bundle differs.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from sbam_contracts._jsonschema import contract_schema
from sbam_contracts.manifest import VERSION_PATTERN

Version = Annotated[str, Field(pattern=VERSION_PATTERN)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WorkflowVersion(_Strict):
    id: uuid.UUID
    workflow_id: uuid.UUID
    version: Version
    sow_version_id: uuid.UUID
    workflow_manifest_id: uuid.UUID
    change_reason: Annotated[str, Field(max_length=500)]
    frozen_at: datetime
    superseded: bool


class WorkflowVersionList(_Strict):
    items: list[WorkflowVersion]


class NewVersionRequest(_Strict):
    change_reason: Annotated[str, Field(min_length=1, max_length=500)]


class NewVersionStarted(_Strict):
    workflow_id: uuid.UUID
    sub_skill_id: uuid.UUID
    next_version: Version  # the version the patch will be frozen as


class NodeEvidence(_Strict):
    """Where a Sub-Skill certificate's evidence lives (ids only; the screens link to them)."""

    code_attempt_id: Annotated[str, Field(max_length=100)] | None = None
    test_run_id: Annotated[str, Field(max_length=100)] | None = None
    sandbox_run_id: Annotated[str, Field(max_length=100)] | None = None
    bundle_sha256: Annotated[str, Field(max_length=71)] | None = None


class CertificationNode(_Strict):
    kind: Annotated[str, Field(pattern=r"^(WORKFLOW|MACRO_SKILL|SUB_SKILL)$")]
    id: uuid.UUID
    name: Annotated[str, Field(max_length=200)]
    state: Annotated[str, Field(max_length=40)]
    certified: bool  # a certificate on the node's current content
    certification_id: uuid.UUID | None = None
    content_sha256: Annotated[str, Field(max_length=71)] | None = None
    certified_at: datetime | None = None
    reused_from_version: Version | None = None  # "reused from 1.0.0" (E14.3)
    evidence: NodeEvidence | None = None  # Sub-Skills only
    pending: list[str] = Field(default_factory=list)  # children not certified yet (names)
    children: list["CertificationNode"] = Field(default_factory=list)


class CertificationTree(_Strict):
    workflow_id: uuid.UUID
    version: Annotated[str, Field(max_length=20)]
    root: CertificationNode


class VersionSkill(_Strict):
    skill_id: Annotated[str, Field(max_length=200)]
    bundle_sha256: Annotated[str, Field(max_length=71)] | None = None
    certification_id: uuid.UUID | None = None


class LineageDocument(_Strict):
    document_version_id: uuid.UUID
    title: Annotated[str, Field(max_length=500)]


class LineageExport(_Strict):
    storage_key: Annotated[str, Field(max_length=1024)]
    sha256: Annotated[str, Field(max_length=71)]
    size: Annotated[int, Field(ge=0)]


class Lineage(_Strict):
    documents: list[LineageDocument] = Field(default_factory=list)
    knowledge_version_id: uuid.UUID | None = None
    knowledge_version: Annotated[int, Field(ge=1)] | None = None
    sow_version_id: uuid.UUID
    sow_version: Annotated[int, Field(ge=1)] | None = None
    workflow_manifest_id: uuid.UUID
    manifest_sha256: Annotated[str, Field(max_length=71)] | None = None
    export: LineageExport | None = None  # the newest export of this version, if any


class WorkflowVersionDetail(_Strict):
    version: WorkflowVersion
    skills: list[VersionSkill] = Field(default_factory=list)
    lineage: Lineage


class SkillChange(_Strict):
    skill_id: Annotated[str, Field(max_length=200)]
    change: Annotated[str, Field(pattern=r"^(ADDED|REMOVED|CHANGED)$")]
    from_bundle: Annotated[str, Field(max_length=71)] | None = None
    to_bundle: Annotated[str, Field(max_length=71)] | None = None


class VersionDiff(_Strict):
    from_version: Version
    to_version: Version
    changed: list[SkillChange] = Field(default_factory=list)
    unchanged: Annotated[int, Field(ge=0)] = 0


def schemas() -> dict[str, dict[str, Any]]:
    """File stem -> JSON Schema, for the committed files under `schemas/workflow_versions/`."""
    models: dict[str, type[BaseModel]] = {
        "list": WorkflowVersionList,
        "new_request": NewVersionRequest,
        "new_started": NewVersionStarted,
        "certification_tree": CertificationTree,
        "detail": WorkflowVersionDetail,
        "diff": VersionDiff,
    }
    return {
        stem: contract_schema(model, f"workflow_versions/{stem}") for stem, model in models.items()
    }
