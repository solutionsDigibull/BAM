"""Which of a SOW version's grounding documents are gone now: the one read the approval gate
(`approve.py`, SOW_STALE) and the SOW view's `sources_changed` flag share, so they cannot disagree.
"""

import uuid

from sbam_contracts.knowledge import SourceStatus
from sqlalchemy.orm import Session

from sbam_api.db.repository import TenantContext
from sbam_api.ingest.repository import DocumentVersionRepository
from sbam_api.knowledge.repository import KnowledgeSourceRepository


def vanished_sources(
    session: Session, ctx: TenantContext, knowledge_version_id: uuid.UUID
) -> list[uuid.UUID]:
    """The documents the SOW's knowledge version was built from that are deleted or purged NOW.

    Read at approval time under the `sows` lock, so a restore (state back to active) clears it and
    a delete that commits after this read is caught by the next approval attempt, never by an
    approval already made. Only sources that were ADDED to the knowledge version count: a document
    that failed to be added never grounded anything."""
    added = {
        s.document_version_id
        for s in KnowledgeSourceRepository(session, ctx).of_version(knowledge_version_id)
        if s.status == SourceStatus.ADDED.value
    }
    if not added:
        return []
    live = set(DocumentVersionRepository(session, ctx).active_ids())
    return sorted(added - live)
