"""Verify (#1487): question/answer pairs an LLM writes from a knowledge version's graph.

* `POST P/knowledge/{kv_id}/verify` starts `KnowledgeVerify` for the version: 202 with the run. The
  version must be readable (READY or OUTDATED with its bundle): 409 KNOWLEDGE_NOT_READY otherwise;
  404 for another tenant's or an unassigned project, or an unknown version. One run per project
  (`knowledge-verify-<project_id>`): a newer start replaces a running one. 503 when
  Temporal is down.
* `GET P/knowledge/{kv_id}/verify`: the version and its stored pairs (`None` until first asked).

The handler only checks and starts: the LLM is asked in the worker's activity (`sbam-verify`).
"""

import uuid
from collections.abc import Awaitable, Callable

from sbam_contracts.knowledge import (
    KNOWLEDGE_VERIFY,
    KnowledgeVerification,
    KnowledgeVerifyOut,
    knowledge_verify_workflow_id,
)
from sbam_contracts.pipeline import StageRef
from sbam_contracts.runs import Run, SubjectType, TaskQueue
from sqlalchemy.orm import Session, sessionmaker
from temporalio.client import Client
from temporalio.common import WorkflowIDConflictPolicy

from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import not_found
from sbam_api.core.ids import uuid7
from sbam_api.core.logging import correlation_id_var
from sbam_api.db.repository import TenantContext
from sbam_api.knowledge.graph import readable_version
from sbam_api.knowledge.models import KnowledgeVersion
from sbam_api.knowledge.repository import KnowledgeVersionRepository
from sbam_api.temporal.service import StartSpec, start_run


def check_readable(
    sessions: sessionmaker[Session], user: CurrentUser, project_id: uuid.UUID, kv_id: uuid.UUID
) -> None:
    """404 / 409 before anything starts (see the module doc)."""
    with sessions() as session:
        readable_version(session, user.context(project_id), kv_id)


async def start_verify(
    sessions: sessionmaker[Session],
    get_client: Callable[[], Awaitable[Client]],
    user: CurrentUser,
    project_id: uuid.UUID,
    kv_id: uuid.UUID,
    *,
    with_search_attributes: bool = True,
) -> Run:
    """Start `KnowledgeVerify`; the caller ran `check_readable`."""
    ctx = user.context(project_id)
    client = await get_client()  # OrchestratorUnavailable -> 503
    spec = StartSpec(
        workflow=KNOWLEDGE_VERIFY,
        workflow_id=knowledge_verify_workflow_id(project_id),
        queue=TaskQueue.LLM,
        subject_type=SubjectType.PROJECT,
        subject_id=project_id,
        stage="verify",
        input=StageRef(
            tenant_id=ctx.tenant_id,
            project_id=project_id,
            run_id=uuid7(),
            correlation_id=correlation_id_var.get() or str(uuid7()),
            ref_id=kv_id,
        ),
    )
    return await start_run(
        client,
        sessions,
        spec,
        with_search_attributes=with_search_attributes,
        conflict=WorkflowIDConflictPolicy.TERMINATE_EXISTING,
    )


def _stored(row: KnowledgeVersion) -> KnowledgeVerification | None:
    """The stored pairs, or None when there are none or they are malformed (never a crash)."""
    if not row.verification:
        return None
    try:
        return KnowledgeVerification.model_validate(row.verification)
    except ValueError:
        return None


def get_verify(session: Session, ctx: TenantContext, kv_id: uuid.UUID) -> KnowledgeVerifyOut:
    row: KnowledgeVersion | None = KnowledgeVersionRepository(session, ctx).get(kv_id)
    if row is None:
        raise not_found()
    return KnowledgeVerifyOut(
        knowledge_version_id=row.id,
        version=row.version,
        status=row.state,
        verification=_stored(row),
    )
