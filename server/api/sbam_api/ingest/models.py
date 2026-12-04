"""`documents`, `document_versions` and `upload_reservations` (TD §7.4, issue E4.2).

An upload reservation is one file the FDE announced when asking for an upload token. It is what
the pre-create hook matches the upload against, and what counts toward the 20-file limit until the
upload finishes. Its id is the tusd upload id and, once registered, the document version's id.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sbam_contracts.documents import ScanStatus
from sbam_contracts.state_machines import MachineName
from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, ProjectOwned, scoped_fk, status_check
from sbam_api.state_machine import Stateful, state_check
from sbam_api.state_machine.registry import register_entity

Json = JSON().with_variant(JSONB(), "postgresql")


class ReservationStatus(StrEnum):
    RESERVED = "RESERVED"  # token issued, tus upload not created yet
    CREATED = "CREATED"  # pre-create accepted, bytes are coming
    FINISHED = "FINISHED"  # registered as a new document version
    DUPLICATE = "DUPLICATE"  # same content already in the project: linked, nothing stored twice


class Document(ProjectOwned, Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "project_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id"],
            ["projects.tenant_id", "projects.id"],
            name="fk_documents_tenant_project",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "parent_document_id"],
            ["documents.tenant_id", "documents.project_id", "documents.id"],
            name="fk_documents_tenant_project_parent",
        ),
        CheckConstraint(
            "parent_document_id IS NULL OR parent_document_id <> id", name="parent_not_self"
        ),
    )

    title: Mapped[str] = mapped_column(String(255))  # the uploaded file's name
    # E4.6: an e-mail attachment points at the e-mail's document (same tenant and project, one
    # level; the service enforces both, the table only forbids being its own parent).
    parent_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sbam.documents.id"), index=True
    )
    # E4.7: the member's path inside the parent archive; NULL for an upload or an attachment.
    archive_path: Mapped[str | None] = mapped_column(String(1024))
    # Soft delete (E4.9): `deleted_at` + `deleted_by` say when and by whom, `purge_after` is
    # deleted_at + 90 days, when the daily PurgeDeleted job removes the stored bytes.
    deleted_by: Mapped[str | None] = mapped_column(String(255))
    purge_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DocumentVersion(Stateful, ProjectOwned, Base):
    """`state` changes only through the state-machine service."""

    __tablename__ = "document_versions"
    __table_args__ = (
        state_check(MachineName.DOCUMENT_VERSION),
        status_check(ScanStatus, column="scan_status"),
        UniqueConstraint("tenant_id", "project_id", "id"),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "document_id"],
            ["documents.tenant_id", "documents.project_id", "documents.id"],
            name="fk_document_versions_tenant_project_document",
        ),
    )
    machine = MachineName.DOCUMENT_VERSION

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sbam.documents.id"), index=True)
    storage_key: Mapped[str] = mapped_column(String(255))  # <tenant>/<project>/uploads/<sha256>
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(BigInteger)
    mime: Mapped[str] = mapped_column(String(255))
    # Set once the DocumentIngestion workflow is started; NULL = still to start (Temporal was down).
    ingestion_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The scan (E4.3): NULL until scanned. Nothing may read the file until it is CLEAN.
    scan_status: Mapped[str | None] = mapped_column(String(20))
    scan_signature_version: Mapped[str | None] = mapped_column(String(100))  # clamd VERSION
    scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Why it is REJECTED: MALWARE (the scan), TYPE_MISMATCH, UNSUPPORTED_TYPE, INVALID_ENCODING.
    reject_code: Mapped[str | None] = mapped_column(String(40))
    # Type detection (E4.4), after a CLEAN scan: the type the content really is (an extension such
    # as "pdf" or "tar.gz") and the Filetype master row it maps to (e.g. "Filetype #21").
    detected_type: Mapped[str | None] = mapped_column(String(40))
    filetype_row_label: Mapped[str | None] = mapped_column(String(40))
    # Parsing (E4.5). `parse_report` is the loader's report after the last attempt; `parse_code`
    # says why a PARSE_FAILED version failed (CORRUPT, ENCRYPTED, EMPTY, TIMEOUT, PARSE_ERROR).
    # The derivatives are stored under their own content hash, so each has its own key.
    parse_code: Mapped[str | None] = mapped_column(String(40))
    parse_report: Mapped[dict[str, object] | None] = mapped_column(Json)
    derived_md_key: Mapped[str | None] = mapped_column(String(255))  # doc.md
    derived_json_key: Mapped[str | None] = mapped_column(String(255))  # doc.json
    # #802: how useful the parsed document is for the project's goal (`DocumentRelevance` as JSON).
    # NULL until scored; advisory only, never part of any state decision.
    relevance: Mapped[dict[str, object] | None] = mapped_column(Json)


class UploadReservation(ProjectOwned, Base):
    __tablename__ = "upload_reservations"
    __table_args__ = (
        status_check(ReservationStatus),
        scoped_fk("upload_reservations", "user_id", "users", project=False),
    )

    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)  # one token request
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    name: Mapped[str] = mapped_column(String(255))
    size: Mapped[int] = mapped_column(BigInteger)
    mime: Mapped[str] = mapped_column(String(255))
    # #1217: the file's path inside the folder the FDE picked (validated by the contract); it
    # becomes the document's `archive_path`. Display text only, never a storage key.
    relative_path: Mapped[str | None] = mapped_column(String(1024))
    status: Mapped[str] = mapped_column(String(20), default=ReservationStatus.RESERVED.value)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # end of the hold
    document_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)  # FINISHED / DUPLICATE


Index("ix_documents_purge_after", Document.purge_after)
Index("ix_document_versions_project_sha256", DocumentVersion.project_id, DocumentVersion.sha256)
Index(
    "ix_upload_reservations_project_status", UploadReservation.project_id, UploadReservation.status
)

register_entity(MachineName.DOCUMENT_VERSION, DocumentVersion)
