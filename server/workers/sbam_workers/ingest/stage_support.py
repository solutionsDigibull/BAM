"""Shared helpers for the document-version ingest stages (scan, type detection, parsing).

`master_documents.py` operates on a different model (`MasterDocument`, not `DocumentVersion`), so it
keeps its own `_load`, but reuses `NOT_FOUND`/`gone` for the same error shape.
"""

import logging
import uuid

from sbam_api.audit.outbox import LogSink, dispatch_pending
from sbam_api.db.repository import TenantContext
from sbam_api.ingest.models import DocumentVersion
from sbam_api.ingest.repository import DocumentVersionRepository
from sbam_api.state_machine import TransitionCommand, apply_transition
from sbam_api.state_machine.service import SYSTEM_ACTOR_ID
from sbam_contracts.pipeline import StageRef
from sbam_contracts.state_machines import Actor
from sqlalchemy.orm import Session, sessionmaker
from temporalio.exceptions import ApplicationError

log = logging.getLogger("sbam_workers.ingest.stage_support")

NOT_FOUND = "NotFound"  # the version, its document or its file is gone: retrying cannot help


def gone(what: str) -> ApplicationError:
    return ApplicationError(f"{what} not found", type=NOT_FOUND, non_retryable=True)


def load_version(session: Session, ctx: TenantContext, version_id: uuid.UUID) -> DocumentVersion:
    session.expire_all()
    version: DocumentVersion | None = DocumentVersionRepository(session, ctx).get(version_id)
    if version is None:
        raise gone("document version")
    return version


def transition(
    session: Session, ctx: TenantContext, inp: StageRef, version_id: uuid.UUID, event: str
) -> None:
    apply_transition(
        session,
        ctx,
        TransitionCommand(
            model=DocumentVersion,
            entity_id=version_id,
            event=event,
            actor=Actor.SYSTEM,
            actor_id=SYSTEM_ACTOR_ID,
            correlation_id=inp.correlation_id,
            idempotency_key=f"{inp.run_id}:{event}",
        ),
    )


def dispatch(sessions: sessionmaker[Session]) -> None:
    """After commit only; a failed dispatch leaves the notification pending."""
    try:
        dispatch_pending(sessions, LogSink())
    except Exception as exc:
        log.warning("notification dispatch failed", extra={"exc_type": type(exc).__name__})


__all__ = ["NOT_FOUND", "dispatch", "gone", "load_version", "transition"]
