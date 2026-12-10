"""The real `DocumentUsage` (DF-18): a document that feeds a frozen Workflow version is locked.

Ingest asks through the narrow port `retention.DocumentUsage`; this module owns the answer because
the frozen versions live here (`workflow_versions`). Delete and retry answer 423 for such a
document, and the daily purge leaves it alone (see `feeds_frozen_version`).
"""

import uuid

from sqlalchemy.orm import Session

from sbam_api.db.repository import TenantContext
from sbam_api.versioning.repository import WorkflowVersionRepository


class FrozenDocumentUsage:
    def is_frozen(self, session: Session, ctx: TenantContext, document_id: uuid.UUID) -> bool:
        return WorkflowVersionRepository(session, ctx).uses_document(document_id)
