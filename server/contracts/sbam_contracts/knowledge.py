"""Knowledge (Cognee) adapter contracts (E5.1, TD §5.1, ADR 0001).

Every call to the Cognee adapter takes a `ProjectScope` first: the tenant and project the data
belongs to. The dataset name is derived from it server-side, never from user input. Items and
results carry ids only, never document text (TD §13.1).
"""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from sbam_contracts._jsonschema import contract_schema
from sbam_contracts.okf import BundleCoverage, Location

SHA256_HEX: Final = r"^[0-9a-f]{64}$"
DATASET_PATTERN: Final = r"^sbam_[0-9a-f-]{36}_[0-9a-f-]{36}$"
MAX_TOP_K: Final = 50
MAX_GRAPH_PAGE: Final = 500


class _Dto(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


KNOWLEDGE_REBUILD: Final = "KnowledgeRebuild"  # workflow type of POST P/knowledge/rebuild (E5.2)


def knowledge_workflow_id(project_id: UUID) -> str:
    """One rebuild at a time per project (Temporal's FAIL conflict policy)."""
    return f"knowledge-{project_id}"


def cognee_dataset(tenant_id: UUID, project_id: UUID) -> str:
    """The project's Cognee dataset, `sbam_<tenant>_<project>` (E5.1); the adapter asserts it."""
    return f"sbam_{tenant_id}_{project_id}"


class ProjectScope(_Dto):
    """Tenant + project of every Cognee call (E5.1). SBAM ids are UUIDv7, so any UUID version."""

    tenant_id: UUID
    project_id: UUID


class ItemSource(StrEnum):
    DOCUMENT = "DOCUMENT"  # a parsed document version (doc.md / doc.json)
    MASTERS = "MASTERS"  # the project's master context, masters.jsonl (E3.6)
    MASTER_DOCUMENT = "MASTER_DOCUMENT"  # a parsed master document's doc.md (E3.8b)
    PROJECT_GOAL = "PROJECT_GOAL"  # the FDE's goal for the project, as goal.md (#720)


class KnowledgeItem(_Dto):
    """One file to add to the project's dataset. `source_id` is the document version id, the
    master snapshot id for MASTERS, the master document id for MASTER_DOCUMENT, or the project id
    for PROJECT_GOAL. `source_id` +
    `sha256` is the idempotency key (E5.1-T08).
    """

    source: ItemSource
    source_id: UUID
    sha256: Annotated[str, Field(pattern=SHA256_HEX)]
    storage_key: Annotated[str, Field(min_length=1, max_length=255)]


class AddResult(_Dto):
    added: list[str] = Field(default_factory=list)  # item keys `<source_id>_<sha256>`
    skipped: list[str] = Field(default_factory=list)  # already in the dataset (a retry)


class SearchHit(_Dto):
    """One search result. `text` is shown to the caller only; it is never logged."""

    id: str
    text: str
    score: float | None = None
    source_id: str | None = None  # the item key the hit came from, when Cognee reports it


class GraphNode(_Dto):
    id: str
    type: str | None = None
    name: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class GraphEdge(_Dto):
    source: str
    target: str
    label: str


class GraphPage(_Dto):
    """Nodes sorted by id; the edges whose source node is on this page, so every edge appears on
    exactly one page. `next_cursor` is None on the last page. Totals cover the whole dataset
    (E5.1-T06 compares them across a restart)."""

    nodes: list[GraphNode]
    edges: list[GraphEdge]
    next_cursor: str | None = None
    total_nodes: int
    total_edges: int


# --- knowledge versions (E5.2) -------------------------------------------------------------------


class SourceStatus(StrEnum):
    """A document's fate in one knowledge build (E5.2); the OKF bundle (E5.3) refines ADDED."""

    ADDED = "ADDED"  # in the Cognee dataset of this version
    FAILED = "FAILED"  # not parsed, rejected or Cognee refused it; `reason` says which


class CoverageEntry(_Dto):
    document_version_id: UUID
    status: SourceStatus
    reason: str | None = None  # an error code or type, never document text


class AnchorCheck(_Dto):
    """How many identifiers written in the documents (part numbers, RFQ numbers) became entities.
    A graph can have any entity count; one that misses the documents' own identifiers is wrong."""

    total: int = 0
    found: int = 0
    missing: list[str] = Field(default_factory=list)  # a sample, most frequent first


class KnowledgeCoverage(_Dto):
    documents: list[CoverageEntry] = Field(default_factory=list)
    masters_included: int = 0  # master entries in masters.jsonl (E3.6)
    master_documents: int = 0  # parsed master documents added as master context (E3.8b)
    entities: int = 0  # graph nodes after cognify; the OKF bundle's entity count once it is built
    relations: int = 0  # in the OKF bundle (E5.3)
    chunks: int = 0  # in the OKF bundle (E5.3)
    anchors: AnchorCheck | None = None  # set with the bundle
    extraction: str | None = None  # which models built the graph (provider, LLM, embedder, size)
    bundle: BundleCoverage | None = None  # the OKF bundle's view (E5.3), once it is built


class KnowledgeVersionOut(_Dto):
    """`GET P/knowledge` and the rebuild response's subject (E5.2, TD §7)."""

    id: UUID
    project_id: UUID
    version: Annotated[int, Field(ge=1)]
    status: str  # KnowledgeVersionState
    cognee_dataset: str
    master_snapshot_id: UUID | None = None
    okf_bundle_key: str | None = None
    okf_sha256: str | None = None
    coverage: KnowledgeCoverage = Field(default_factory=KnowledgeCoverage)
    error_reason: str | None = None
    run_id: UUID | None = None


# --- read API (E5.4) -----------------------------------------------------------------------------

MAX_GRAPH_LIMIT: Final = 500
MAX_NEIGHBOURS: Final = 100
MAX_PASSAGE_CHARS: Final = 4000


class KnowledgeCounts(_Dto):
    documents: int = 0
    entities: int = 0
    relations: int = 0
    chunks: int = 0


class CoverageRow(_Dto):
    """One document of a version, ready to show (E5.6): the bundle's view once it exists, else the
    build's. `title` is the uploaded file's name; `reason` is a code, shown as text."""

    document_version_id: UUID
    document_id: UUID | None = None  # for POST P/documents/{document_id}/retry
    title: str
    status: str  # CoverageStatus once the bundle exists, else SourceStatus
    chunks: int = 0
    entities: int = 0
    reason: str | None = None


class KnowledgeVersionSummary(_Dto):
    id: UUID
    version: Annotated[int, Field(ge=1)]
    status: str  # KnowledgeVersionState
    coverage: KnowledgeCoverage
    error_reason: str | None = None
    created_at: datetime
    finished_at: datetime | None = None  # when it became READY or FAILED
    okf_sha256: str | None = None
    counts: KnowledgeCounts = Field(default_factory=KnowledgeCounts)
    documents: list[CoverageRow] = Field(default_factory=list)


class KnowledgeVersionList(_Dto):
    """`GET P/knowledge`: this project's versions, newest first."""

    versions: list[KnowledgeVersionSummary]


class GraphApiNode(_Dto):
    id: str
    type: str
    name: str
    degree: Annotated[int, Field(ge=0)] = 0  # relations touching it in the whole version


class GraphApiEdge(_Dto):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    id: str
    type: str
    from_: str = Field(alias="from")
    to: str
    external: bool = False  # `to` is not on this page


class KnowledgeGraphPage(_Dto):
    """`GET P/knowledge/{kv_id}/graph`: nodes sorted by id; each edge on its `from` node's page."""

    knowledge_version_id: UUID
    status: str  # READY or OUTDATED (an older version stays readable)
    nodes: list[GraphApiNode]
    edges: list[GraphApiEdge]
    next_cursor: str | None = None
    total_estimate: Annotated[int, Field(ge=0)]


class SourcePassage(_Dto):
    document_version_id: UUID
    title: str
    location: Location
    text: Annotated[str, Field(max_length=MAX_PASSAGE_CHARS)]  # full text: the OKF bundle
    truncated: bool = False


MAX_DIFF_LIST = 100  # names listed per side; the counts are always complete


class DiffEntity(_Dto):
    name: str
    type: str
    degree: Annotated[int, Field(ge=0)] = 0


class KnowledgeDiff(_Dto):
    """`GET P/knowledge/{kv_id}/diff?against={older}`: what the graph gained and lost between two
    versions. An entity is the same when its name is the same (ignoring case and spacing): node ids
    change whenever the graph is rebuilt, names are what people recognise."""

    knowledge_version_id: UUID
    against_version_id: UUID
    version: int
    against_version: int
    added: Annotated[int, Field(ge=0)]
    removed: Annotated[int, Field(ge=0)]
    unchanged: Annotated[int, Field(ge=0)]
    retyped: Annotated[int, Field(ge=0)]  # same name, another type
    relations_added: Annotated[int, Field(ge=0)]
    relations_removed: Annotated[int, Field(ge=0)]
    added_entities: list[DiffEntity] = Field(default_factory=list)  # most connected first
    removed_entities: list[DiffEntity] = Field(default_factory=list)
    documents_added: list[str] = Field(default_factory=list)  # file names
    documents_removed: list[str] = Field(default_factory=list)


class KnowledgeNodeDetail(_Dto):
    """`GET P/knowledge/{kv_id}/nodes/{node_id}`."""

    knowledge_version_id: UUID
    status: str
    node: GraphApiNode
    neighbours: list[GraphApiNode]
    has_more: bool = False  # more than MAX_NEIGHBOURS neighbours
    source_passages: list[SourcePassage]


# ---- Verify (#1487): question/answer pairs an LLM writes from a READY version's graph ------------

KNOWLEDGE_VERIFY: Final = "KnowledgeVerify"  # workflow type of POST P/knowledge/{kv_id}/verify
VERIFY_PAIRS: Final = 5  # how many pairs are asked for (the model may give fewer, never more)
MAX_VERIFY_QUESTION: Final = 300
MAX_VERIFY_ANSWER: Final = 1500


def knowledge_verify_workflow_id(project_id: UUID) -> str:
    """One Verify run per project; a newer start replaces a running one (the newest ask wins)."""
    return f"knowledge-verify-{project_id}"


class VerifyPair(_Dto):
    """A question about the project's material, and the answer the graph gives."""

    question: Annotated[str, Field(min_length=1, max_length=MAX_VERIFY_QUESTION, pattern=r"\S")]
    answer: Annotated[str, Field(min_length=1, max_length=MAX_VERIFY_ANSWER, pattern=r"\S")]


class KnowledgeVerifyAnswer(_Dto):
    """What the model answers (`sbam-verify`, prompt `verify-knowledge`); nothing else is kept."""

    pairs: Annotated[list[VerifyPair], Field(min_length=1, max_length=VERIFY_PAIRS)]


class KnowledgeVerification(_Dto):
    """Stored on the knowledge version (`knowledge_versions.verification`). FAILED carries a code
    (`error`), never model or document text."""

    state: Literal["READY", "FAILED"]
    pairs: list[VerifyPair] = Field(default_factory=list)
    error: Annotated[str | None, Field(max_length=120)] = None
    generated_at: datetime


class KnowledgeVerifyOut(_Dto):
    """`GET P/knowledge/{kv_id}/verify`: the version and its stored pairs (None: not asked yet)."""

    knowledge_version_id: UUID
    version: Annotated[int, Field(ge=1)]
    status: str  # KnowledgeVersionState
    verification: KnowledgeVerification | None = None


def schemas() -> dict[str, dict[str, Any]]:
    """File stem -> JSON Schema, for the committed files under `schemas/knowledge/`."""
    return {
        "version_list": contract_schema(KnowledgeVersionList, "knowledge/version_list"),
        "graph_page": contract_schema(KnowledgeGraphPage, "knowledge/graph_page"),
        "node_detail": contract_schema(KnowledgeNodeDetail, "knowledge/node_detail"),
        "diff": contract_schema(KnowledgeDiff, "knowledge/diff"),
        "verify": contract_schema(KnowledgeVerifyOut, "knowledge/verify"),
    }
