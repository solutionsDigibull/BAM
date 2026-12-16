"""Knowledge build cancel on the joined command (FDE role, tenant-context lease).

Sets the cancel request once (a repeat is a no-op, a repeated key answers the version as it is
now); the build worker's heartbeat ends the build, never this. The service's own rollback-and-retry
on a lost race with the worker is not allowed inside a command, so a lost race is an explicit 409
retry. Not mounted by default.
"""

import uuid
from typing import Any

from sbam_contracts.api import ErrorCode
from sbam_contracts.knowledge import KnowledgeVersionOut
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.knowledge import service
from sbam_api.knowledge.models import KnowledgeVersion
from sbam_api.knowledge.repository import KnowledgeVersionRepository
from sbam_api.projects.joined import require_fde_active


def cancel_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    kv_id: uuid.UUID,
    key: str | None,
) -> KnowledgeVersionOut:
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> KnowledgeVersionOut:
        require_fde_active(session, user, project_id)
        with operation_correlation(operation):
            try:
                with session.begin_nested():
                    return service._request_cancel_once(
                        session, user, project_id, kv_id, idempotency_key=key
                    )
            except (StaleDataError, IntegrityError):
                raise ApiError(
                    409,
                    ErrorCode.CONFLICT,
                    "Edited at the same time",
                    "The build changed at the same moment; try again.",
                    headers={"Retry-After": "1"},
                ) from None

    return run_joined(
        runtime,
        user,
        business,
        command="knowledge_cancel",
        payload=[str(project_id), str(kv_id)],
        key=operation,
        role=SessionRole.FDE,
        commit_as_flush=True,
    )


async def rebuild_via_runtime(
    runtime: JoinedCommandRuntime,
    sessions: Any,
    get_client: Any,
    user: CurrentUser,
    project_id: uuid.UUID,
    *,
    idempotency_key: str | None = None,
    with_search_attributes: bool = True,
) -> Any:
    """Commit-first template: ONE joined command (BUILDING version allocated for a server-generated
    run id + KNOWLEDGE_REBUILD_STARTED audit + lease + journal), then `KnowledgeRebuild` starts
    OUTSIDE the lock under the deterministic id with `conflict=FAIL`. The workflow's own
    `allocate_version(run_id)` finds the committed version. A rejected start is compensated
    (version -> FAILED); a crash in the gap is re-driven by
    `sbam_workers.mirror.start_orphan_rebuilds`."""
    import asyncio

    from sbam_contracts.state_machines import Actor
    from temporalio.common import WorkflowIDConflictPolicy

    from sbam_api.core.ids import uuid7
    from sbam_api.core.logging import correlation_id_var
    from sbam_api.core.offload import session_scope
    from sbam_api.knowledge.service import KnowledgeBuilding, rebuild_spec
    from sbam_api.pipeline.service import TemporalUnavailable
    from sbam_api.state_machine import TransitionCommand, apply_transition
    from sbam_api.temporal.client import OrchestratorUnavailable
    from sbam_api.temporal.service import PipelineRunning, start_run

    ctx = user.context(project_id)
    correlation_id = correlation_id_var.get() or str(uuid7())
    if idempotency_key:
        async with session_scope(sessions) as look:
            replay = await asyncio.to_thread(
                service._prior_rebuild, look, user, project_id, idempotency_key
            )
        if replay is not None:
            return replay
    run_id = uuid7()
    operation = idempotency_key or "op-" + uuid.uuid4().hex

    def commit(session: Session) -> None:
        require_fde_active(session, user, project_id)
        with operation_correlation(operation):
            service._check_rebuildable(session, user, project_id)
            service._commit_rebuild(
                session,
                user,
                project_id,
                service.PendingKnowledgeRun(id=run_id),
                idempotency_key,
                correlation_id,
            )

    await asyncio.to_thread(
        run_joined, runtime, user, commit,
        command="knowledge_rebuild", payload=[str(project_id)], key=operation,
        role=SessionRole.FDE, commit_as_flush=True,
    )  # fmt: skip
    try:
        client = await get_client()
        return await start_run(
            client, sessions, rebuild_spec(ctx.tenant_id, project_id, run_id, correlation_id),
            with_search_attributes=with_search_attributes,
            conflict=WorkflowIDConflictPolicy.FAIL,
        )  # fmt: skip
    except PipelineRunning:
        raise KnowledgeBuilding() from None  # another start owns the id: harmless
    except OrchestratorUnavailable:

        def compensate(session: Session) -> None:
            with operation_correlation(operation):
                row = KnowledgeVersionRepository(session, ctx).by_run(run_id)
                if row is not None:
                    apply_transition(
                        session, ctx,
                        TransitionCommand(
                            model=KnowledgeVersion, entity_id=row.id, event="build_failed",
                            actor=Actor.SYSTEM, actor_id="SYSTEM", correlation_id=operation,
                            idempotency_key=f"{run_id}:start_rejected",
                        ),
                    )  # fmt: skip

        await asyncio.to_thread(
            run_joined, runtime, user, compensate,
            command="knowledge_rebuild_compensate", payload=[str(project_id), str(run_id)],
            key="op-" + uuid.uuid4().hex, role=SessionRole.FDE, commit_as_flush=True,
        )  # fmt: skip
        raise TemporalUnavailable() from None
