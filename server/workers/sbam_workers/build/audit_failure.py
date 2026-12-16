"""Shared idempotent "build stage failed" audit writer.

`image_stage.py`, `server_stage.py` and `ui_stage.py`'s `failed()` methods each wrote the same
`<entity>_failed` audit row the same way: hash `(error.code, str(error))` into a short digest,
key on it so a Temporal retry after a failure that already recorded its row never writes a
second one, and store `{"code", "message"}` (message capped at 300 chars). Only the entity and
action strings differed. This is that one implementation.
"""

import hashlib
import uuid
from typing import Protocol

from sbam_api.audit import repository as audit
from sbam_api.state_machine.service import SYSTEM_ACTOR_ID
from sbam_contracts.pipeline import WorkflowRef
from sqlalchemy.orm import Session, sessionmaker

from sbam_workers.fenced import run_fenced


class CodedError(Protocol):
    """What `record_build_failure` needs from a stage's own error type: a stable `code` and a
    human-readable `str()`."""

    code: str


def record_build_failure(
    sessions: sessionmaker[Session],
    *,
    entity: str,
    failed_action: str,
    inp: WorkflowRef,
    error: CodedError,
) -> uuid.UUID:
    digest = hashlib.sha256(f"{error.code}:{error}".encode()).hexdigest()[:16]
    key = f"{failed_action}:{digest}"

    def find(session: Session) -> uuid.UUID:
        row = audit.find_by_key(session, inp.tenant_id, entity, str(inp.workflow_id), key)
        if row is None:
            raise RuntimeError("the committed failure row is missing")
        return row.id

    def business(session: Session) -> uuid.UUID:
        row = audit.find_by_key(session, inp.tenant_id, entity, str(inp.workflow_id), key)
        if row is None:
            row = audit.record(
                session,
                tenant_id=inp.tenant_id,
                actor_id=SYSTEM_ACTOR_ID,
                action=failed_action,
                entity_type=entity,
                entity_id=str(inp.workflow_id),
                correlation_id=inp.correlation_id,
                after={"code": error.code, "message": str(error)[:300]},
                idempotency_key=key,
            )
            session.commit()
        return row.id

    out = run_fenced(
        sessions, inp.tenant_id, inp.run_id, f"{failed_action}:{digest}", [key], business, find
    )
    if out is None:
        raise RuntimeError("fenced activity returned no value")
    return out
