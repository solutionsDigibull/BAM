"""GET P/sow/clarifications: the questions SBAM asks the FDE before it writes the SOW.

The same shape as the export (`exports.py`): the handler never calls the model. The `SowClarify`
workflow (`sow-clarify-<knowledge_version_id>`; a second request joins the running one) asks in a
worker, and the handler awaits its result asynchronously for up to 60 s: then 200 with the
questions (possibly none), or 503 CLARIFY_TIMEOUT with `Retry-After` (the model call carries on and
the retry is answered from the derivative cache). Nothing is stored.

409: KNOWLEDGE_NOT_READY (no READY knowledge version), PROJECT_ARCHIVED. 404 for another tenant's or
an unassigned project.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Final

from sbam_contracts.api import ErrorCode
from sbam_contracts.pipeline import StageRef
from sbam_contracts.runs import TaskQueue
from sbam_contracts.sow_api import SOW_CLARIFY, sow_clarify_workflow_id
from sbam_contracts.sow_clarify import ClarificationQuestions
from sbam_contracts.state_machines import KnowledgeVersionState
from sqlalchemy.orm import Session, sessionmaker
from temporalio.client import Client, WorkflowFailureError
from temporalio.common import WorkflowIDConflictPolicy
from temporalio.service import RPCError

from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError, not_found
from sbam_api.core.ids import uuid7
from sbam_api.core.logging import correlation_id_var
from sbam_api.core.request_session import request_scoped
from sbam_api.knowledge.repository import KnowledgeVersionRepository
from sbam_api.pipeline.service import TemporalUnavailable
from sbam_api.projects.repository import ProjectRepository
from sbam_api.projects.service import project_archived
from sbam_api.temporal.client import RPC_TIMEOUT, OrchestratorUnavailable

CLARIFY_WAIT_SECONDS: Final = 60.0
RETRY_AFTER_SECONDS: Final = 30


def clarify_timeout() -> ApiError:
    return ApiError(
        503,
        ErrorCode.CLARIFY_TIMEOUT,
        "The questions are still being prepared",
        "Try again shortly.",
        headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
    )


def _knowledge_version(session: Session, user: CurrentUser, project_id: uuid.UUID) -> uuid.UUID:
    ctx = user.context(project_id)
    project = ProjectRepository(session, user.context()).get(project_id)
    if project is None:
        raise not_found()
    if project.status == "ARCHIVED":
        raise project_archived()
    ready = KnowledgeVersionRepository(session, ctx).in_state(KnowledgeVersionState.READY)
    if not ready:
        raise ApiError(409, ErrorCode.KNOWLEDGE_NOT_READY, "No READY knowledge version")
    return ready[-1].id


async def clarification_questions(
    sessions: sessionmaker[Session],
    get_client: Callable[[], Awaitable[Client]],
    user: CurrentUser,
    project_id: uuid.UUID,
    *,
    wait_seconds: float | None = None,
) -> ClarificationQuestions:
    def check() -> uuid.UUID:
        with request_scoped(sessions) as session:  # ends its transaction before the wait
            return _knowledge_version(session, user, project_id)

    kv = await asyncio.to_thread(check)
    inp = StageRef(
        tenant_id=user.context(project_id).tenant_id,
        project_id=project_id,
        run_id=uuid7(),
        correlation_id=correlation_id_var.get() or str(uuid7()),
        ref_id=kv,
    )
    try:
        client = await get_client()
        handle = await client.start_workflow(
            SOW_CLARIFY,
            inp,
            id=sow_clarify_workflow_id(kv),
            task_queue=TaskQueue.LLM.value,
            id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
            result_type=ClarificationQuestions,
            rpc_timeout=RPC_TIMEOUT,
        )
    except (OrchestratorUnavailable, RPCError):
        raise TemporalUnavailable() from None
    try:
        wait = CLARIFY_WAIT_SECONDS if wait_seconds is None else wait_seconds
        result: ClarificationQuestions = await asyncio.wait_for(handle.result(), wait)
    except (TimeoutError, WorkflowFailureError):
        raise clarify_timeout() from None
    return result
