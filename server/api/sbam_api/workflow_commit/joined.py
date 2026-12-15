# ruff: noqa: E501
"""Workflow Commit request (`POST W/commit`) on the joined command (FDE role).

COMMIT-FIRST with a same-key completion (no compensation): ONE joined command evaluates the checks, verifies that the
FDE approved the hash they saw, and commits the `WORKFLOW_COMMIT_REQUESTED` approval audit (who, which manifest hash,
the request key) with the lease and the journal. AFTER it, outside any lock, `WorkflowCommit` starts under its
deterministic id with `USE_EXISTING` (a Commit that is running is never started twice). The approval is a durable
decision, not a state that can be rolled back, and every step of the workflow is idempotent, so a lost start is
finished by pressing Commit again with the SAME key: the approval already exists, so the command is skipped and only
the start is repeated (the screen shows COMMITTING meanwhile)."""

import asyncio
import uuid
from typing import Any

from sbam_contracts.api import ErrorCode
from sbam_contracts.runs import SubjectType, TaskQueue
from sbam_contracts.workflow_commit import (
    WORKFLOW_COMMIT,
    CommitAccepted,
    WorkflowCommitInput,
    workflow_commit_id,
)
from sqlalchemy.orm import Session

from sbam_api.audit.repository import find_by_key, record
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.core.ids import uuid7
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import correlation_id_var, operation_correlation
from sbam_api.core.offload import session_scope
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.pipeline.service import TemporalUnavailable
from sbam_api.projects.joined import require_assigned_fde
from sbam_api.temporal.client import OrchestratorUnavailable
from sbam_api.temporal.service import StartSpec, start_run
from sbam_api.workflow_commit import checks, service


def _approved_before(
    session: Session,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    manifest_hash: str,
    key: str,
) -> bool:
    ctx = user.context(project_id)
    prior = find_by_key(
        session, ctx.tenant_id, service.ENTITY, str(workflow_id), service.KEY_PREFIX + key
    )
    if prior is None:
        return False
    if (prior.after or {}).get("manifest_hash") != manifest_hash:
        raise ApiError(
            422,
            ErrorCode.IDEMPOTENCY_KEY_REUSED,
            "Idempotency-Key already used with a different request",
        )
    return True


async def request_commit_via_runtime(
    runtime: JoinedCommandRuntime, sessions: Any, storage: Any, get_client: Any, user: CurrentUser,
    project_id: uuid.UUID, workflow_id: uuid.UUID, if_match: str | None, key: str,
) -> CommitAccepted:  # fmt: skip
    manifest_hash = service.hash_of_if_match(if_match)
    correlation_id = correlation_id_var.get() or str(uuid7())
    ctx = user.context(project_id)
    async with session_scope(sessions) as look:
        known = await asyncio.to_thread(
            _approved_before, look, user, project_id, workflow_id, manifest_hash, key
        )
    if not known:

        def commit(session: Session) -> None:
            require_assigned_fde(session, user, project_id)
            evaluation = checks.evaluate(session, ctx, workflow_id, storage)
            if not evaluation.approved(manifest_hash):
                raise service.stale()
            if not evaluation.ready:
                raise service.CommitRefused(evaluation.reasons())
            with operation_correlation(key):
                record(
                    session, tenant_id=ctx.tenant_id, actor_id=str(user.user_id), action=service.REQUESTED,
                    entity_type=service.ENTITY, entity_id=str(workflow_id), correlation_id=correlation_id,
                    after={"manifest_hash": manifest_hash, "version": evaluation.workflow.version},
                    idempotency_key=service.KEY_PREFIX + key,
                )  # fmt: skip

        await asyncio.to_thread(
            run_joined, runtime, user, commit,
            command="workflow_commit_request", payload=[str(project_id), str(workflow_id), manifest_hash],
            key=key, role=SessionRole.FDE,
        )  # fmt: skip
    spec = StartSpec(
        workflow=WORKFLOW_COMMIT,
        workflow_id=workflow_commit_id(workflow_id),
        queue=TaskQueue.CERTIFY,
        subject_type=SubjectType.PROJECT,
        subject_id=project_id,
        stage="recheck",
        input=WorkflowCommitInput(
            tenant_id=ctx.tenant_id, project_id=project_id, run_id=uuid7(), correlation_id=correlation_id,
            workflow_id=workflow_id, manifest_hash=manifest_hash, actor_id=str(user.user_id),
        ),
    )  # fmt: skip
    try:
        client = await get_client()
        run = await start_run(client, sessions, spec)
    except OrchestratorUnavailable:
        raise TemporalUnavailable() from None  # the approval stands: press Commit again with the same key
    return CommitAccepted(run=run, manifest_hash=manifest_hash)
