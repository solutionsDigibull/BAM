"""`knowledge_versions` and `knowledge_sources` (TD §7, E5.2).

A knowledge version is one Cognee build of a project, numbered 1, 2, ... per project. At most one
is BUILDING at a time (partial unique index) and at most one READY: a new READY supersedes the
previous one (OUTDATED), and a FAILED build leaves the previous READY version usable.
`run_id` is the run that builds it, so an activity retry finds its own version instead of
allocating another. `knowledge_sources` lists the document versions a build used, one row each.
"""

import uuid
from datetime import datetime

from sbam_contracts.knowledge import SourceStatus
from sbam_contracts.state_machines import KnowledgeVersionState, MachineName
from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import SCHEMA, Base, ProjectOwned, scope_key, scoped_fk, status_check
from sbam_api.state_machine import Stateful, state_check
from sbam_api.state_machine.registry import register_entity

Json = JSON().with_variant(JSONB(), "postgresql")


class KnowledgeVersion(Stateful, ProjectOwned, Base):
    """`state` changes only through the state-machine service."""

    __tablename__ = "knowledge_versions"
    __table_args__ = (
        state_check(MachineName.KNOWLEDGE_VERSION),
        UniqueConstraint("project_id", "version"),
        UniqueConstraint("run_id"),
        scope_key(),
        scoped_fk("knowledge_versions", "master_snapshot_id", "master_snapshots"),
    )
    machine = MachineName.KNOWLEDGE_VERSION

    version: Mapped[int] = mapped_column(Integer)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    cognee_dataset: Mapped[str] = mapped_column(String(120))
    master_snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(f"{SCHEMA}.master_snapshots.id")
    )
    okf_bundle_key: Mapped[str | None] = mapped_column(String(255))  # E5.3
    okf_sha256: Mapped[str | None] = mapped_column(String(64))  # E5.3
    coverage: Mapped[dict[str, object]] = mapped_column(Json, default=dict)  # KnowledgeCoverage
    error_reason: Mapped[str | None] = mapped_column(String(300))  # a code, never document text
    # #1199: the FDE asked to stop this BUILDING version; the build's heartbeat ends it FAILED
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested_by: Mapped[str | None] = mapped_column(String(255))
    # #1487: the Verify questions and answers (KnowledgeVerification); None until first asked
    verification: Mapped[dict[str, object] | None] = mapped_column(Json, nullable=True)


class KnowledgeSource(ProjectOwned, Base):
    __tablename__ = "knowledge_sources"
    __table_args__ = (
        UniqueConstraint("knowledge_version_id", "document_version_id"),
        status_check(SourceStatus),
        scoped_fk("knowledge_sources", "document_version_id", "document_versions"),
        scoped_fk("knowledge_sources", "knowledge_version_id", "knowledge_versions"),
    )

    knowledge_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(f"{SCHEMA}.knowledge_versions.id"), index=True
    )
    document_version_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey(f"{SCHEMA}.document_versions.id")
    )
    sha256: Mapped[str | None] = mapped_column(String(64))  # of the doc.md that was added
    status: Mapped[str] = mapped_column(String(20))  # SourceStatus
    reason: Mapped[str | None] = mapped_column(String(300))


# One BUILDING version per project: a second build (pipeline or rebuild) is refused by the DB too.
Index(
    "uq_knowledge_versions_one_building",
    KnowledgeVersion.project_id,
    unique=True,
    postgresql_where=KnowledgeVersion.state == KnowledgeVersionState.BUILDING.value,
    sqlite_where=KnowledgeVersion.state == KnowledgeVersionState.BUILDING.value,
)

register_entity(MachineName.KNOWLEDGE_VERSION, KnowledgeVersion)
