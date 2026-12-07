"""Tenant-scoped queries for `workflow_versions`. Rows are only inserted."""

import uuid
from typing import Any

from sbam_contracts.knowledge import SourceStatus
from sqlalchemy import ColumnElement, exists, or_, select

from sbam_api.db.repository import TenantScopedRepository
from sbam_api.ingest.models import DocumentVersion
from sbam_api.knowledge.models import KnowledgeSource
from sbam_api.schema_sql.models import WorkflowSchema
from sbam_api.sow.models import SowVersion
from sbam_api.versioning.models import WorkflowVersionRow


def feeds_frozen_version(document_id: Any) -> ColumnElement[bool]:
    """True when the document feeds a frozen Workflow version (DF-18). `document_id` is a value,
    or a column of an outer query (then the clause is correlated, e.g. `Document.id`).

    A `workflow_versions` row exists only for a frozen version (written frozen, never changed), so
    "frozen" is "a row exists". Two paths lead there:
    * knowledge: one of the document's versions is an ADDED source of the knowledge version an
      approved SOW version was generated from, and that SOW version has a frozen Workflow version;
    * schema.sql: the document is the uploaded base of a Workflow that has a frozen version.
    Every hop stays inside the document's own project.
    """
    via_knowledge = (
        select(KnowledgeSource.id)
        .join(DocumentVersion, DocumentVersion.id == KnowledgeSource.document_version_id)
        .join(SowVersion, SowVersion.knowledge_version_id == KnowledgeSource.knowledge_version_id)
        .join(WorkflowVersionRow, WorkflowVersionRow.sow_version_id == SowVersion.id)
        .where(
            DocumentVersion.document_id == document_id,
            KnowledgeSource.status == SourceStatus.ADDED.value,
            KnowledgeSource.project_id == DocumentVersion.project_id,
            SowVersion.project_id == DocumentVersion.project_id,
            WorkflowVersionRow.project_id == DocumentVersion.project_id,
        )
    )
    via_schema = (
        select(WorkflowSchema.id)
        .join(WorkflowVersionRow, WorkflowVersionRow.workflow_id == WorkflowSchema.workflow_id)
        .where(
            WorkflowSchema.source_document_id == document_id,
            WorkflowVersionRow.project_id == WorkflowSchema.project_id,
        )
    )
    return or_(exists(via_knowledge), exists(via_schema))


class WorkflowVersionRepository(TenantScopedRepository[WorkflowVersionRow]):
    """Use with a context that names the project."""

    model = WorkflowVersionRow

    def of_workflow(self, workflow_id: uuid.UUID) -> list[WorkflowVersionRow]:
        """Newest first."""
        query = self._scoped().where(WorkflowVersionRow.workflow_id == workflow_id)
        rows = self.session.scalars(query)
        return sorted(rows, key=lambda r: (r.major, r.patch), reverse=True)

    def of_project(self) -> list[WorkflowVersionRow]:
        """Every frozen version of the project, newest first."""
        rows = self.session.scalars(self._scoped())
        return sorted(rows, key=lambda r: (r.major, r.patch), reverse=True)

    def uses_document(self, document_id: uuid.UUID) -> bool:
        """Does this project's document feed one of its frozen Workflow versions? (DF-18)"""
        query = select(feeds_frozen_version(document_id)).where(
            exists(
                select(DocumentVersion.id).where(
                    DocumentVersion.document_id == document_id,
                    DocumentVersion.tenant_id == self.ctx.tenant_id,
                    DocumentVersion.project_id == self.ctx.project_id,
                )
            )
        )
        return bool(self.session.scalar(query))

    def record(self, values: dict[str, Any]) -> WorkflowVersionRow:
        """Insert once per (workflow_id, version); a retried freeze gets the row it wrote."""
        found = self.session.scalars(
            self._scoped().where(
                WorkflowVersionRow.workflow_id == values["workflow_id"],
                WorkflowVersionRow.version == values["version"],
            )
        ).first()
        if found is not None:
            return found
        return self.add(WorkflowVersionRow(**values))
