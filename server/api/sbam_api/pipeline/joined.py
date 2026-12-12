# ruff: noqa: E501
"""Pipeline start on the joined command: COMMIT FIRST, START OUTSIDE THE LOCK.

1. One joined command (state transition + `PIPELINE_STARTED` audit + lease + journal, one commit) with a
   SERVER-GENERATED `run_id` that is also the workflow input's run id; the START transition is keyed on it
   (`start_processing_key`), so the workflow's own copy is the same idempotent transition.
2. AFTER the commit and with no row lock held, Temporal is started with the deterministic id
   `pipeline-{project_id}` and `conflict=FAIL`: a racing second start (sweep or request) fails harmlessly.
3. A start that Temporal rejects is compensated by its own joined command (the project goes back to the
   retryable *_FAILED state); a process that dies between 1 and 2 is re-driven by the sweep
   (`sbam_workers.mirror.start_orphans`), bounded by `MAX_START_ATTEMPTS`.
Never a database write and a Temporal start in one step. Not mounted by default."""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sbam_contracts.pipeline import PipelineInput, ResumeState
from sbam_contracts.runs import Run, pipeline_workflow_id
from sbam_contracts.state_machines import ProjectPipelineState as P
from sqlalchemy.orm import Session, sessionmaker
from temporalio.client import Client

from sbam_api.core.auth import CurrentUser
from sbam_api.core.ids import uuid7
from sbam_api.core.job_grants import create_user_attributed_grant
from sbam_api.core.job_lineage import create_root_lineage
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import correlation_id_var, operation_correlation
from sbam_api.core.offload import session_scope
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.pipeline import service
from sbam_api.pipeline.service import PendingRun
from sbam_api.projects.joined import require_fde_active
from sbam_api.temporal.client import OrchestratorUnavailable
from sbam_api.temporal.service import PipelineRunning

MAX_RUN_SECONDS = 24 * 3600  # the existing maximum lease of a user-attributed run
MAX_START_ATTEMPTS = (
    5  # sweep re-drives per committed start before it is compensated to a terminal failure
)


@dataclass(frozen=True)
class Committed:
    pending: PendingRun
    pipeline_input: PipelineInput
    before: P  # the state the start left (decides the compensation event)


def failed_event(before: P) -> str:
    """The system event that returns a start which never reached Temporal to its retryable failed state."""
    return "knowledge_failed" if before is P.KNOWLEDGE_FAILED else "ingestion_failed"


def commit_start(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    key: str | None,
    correlation_id: str,
    with_search_attributes: bool,
    workflow_created_resume: ResumeState | None = None,
) -> Committed:
    operation = key or "op-" + uuid.uuid4().hex
    run_id = uuid7()

    def business(session: Session) -> Committed:
        require_fde_active(session, user, project_id)
        with operation_correlation(operation):
            project, documents, resume = service._check_startable(session, user, project_id)
            before = P(project.state)
            if before is P.WORKFLOW_CREATED:
                resume = service._resume_generate(session, user, project_id, before)
            pending = PendingRun(id=run_id, temporal_workflow_id=pipeline_workflow_id(project_id))
            service._commit_start(session, user, project, pending, key, correlation_id)  # type: ignore[arg-type]
            # The run's AUTHORITY (job-authority.md): a USER_ATTRIBUTED grant + the ROOT lineage row of its run tree, minted in
            # this same commit. Every activity of the pipeline (and its registered children) is judged against it, live.
            workflow_id = pipeline_workflow_id(project_id)
            create_user_attributed_grant(
                session, project_id, workflow_id, str(run_id), user.user_id, MAX_RUN_SECONDS
            )
            create_root_lineage(session, workflow_id, str(run_id), "pipeline")
            return Committed(
                pending,
                PipelineInput(
                    tenant_id=user.context(project_id).tenant_id,
                    project_id=project_id,
                    run_id=run_id,
                    correlation_id=correlation_id,
                    actor_id=str(user.user_id),
                    document_version_ids=documents,  # from the database, never from the request
                    search_attributes=with_search_attributes,
                    resume=resume,
                ),
                before,
            )

    return run_joined(
        runtime,
        user,
        business,
        command="pipeline_start",
        payload=[str(project_id)],
        key=operation,
        role=SessionRole.FDE,
        commit_as_flush=True,
    )


def compensate_start(
    runtime: JoinedCommandRuntime, user: CurrentUser, project_id: uuid.UUID, committed: Committed
) -> None:
    """The committed start never reached Temporal: back to the retryable failed state (system actor)."""
    from sbam_contracts.state_machines import Actor

    from sbam_api.projects.models import Project
    from sbam_api.state_machine.service import TransitionCommand, apply_transition

    if committed.before is P.WORKFLOW_CREATED:  # nothing moved (a restart at the Generate wait)
        return
    operation = "op-" + uuid.uuid4().hex

    def business(session: Session) -> None:
        with operation_correlation(operation):
            apply_transition(
                session,
                user.context(project_id),
                TransitionCommand(
                    model=Project,
                    entity_id=project_id,
                    event=failed_event(committed.before),
                    actor=Actor.SYSTEM,
                    actor_id="SYSTEM",
                    correlation_id=operation,
                    idempotency_key=f"{committed.pending.id}:start_rejected",
                ),
            )

    run_joined(
        runtime,
        user,
        business,
        command="pipeline_start_compensate",
        payload=[str(project_id), str(committed.pending.id)],
        key=operation,
        role=SessionRole.FDE,
        commit_as_flush=True,
    )


async def start_via_runtime(
    runtime: JoinedCommandRuntime,
    sessions: sessionmaker[Session],
    get_client: Callable[[], Awaitable[Client]],
    user: CurrentUser,
    project_id: uuid.UUID,
    *,
    idempotency_key: str | None = None,
    with_search_attributes: bool = True,
) -> Run:
    correlation_id = correlation_id_var.get() or str(uuid7())
    if idempotency_key:  # a retry of a request that already committed: the same run
        async with session_scope(sessions) as session:
            replay = await asyncio.to_thread(
                service._prior_start, session, user, project_id, idempotency_key
            )
        if replay is not None:
            return replay
    committed = await asyncio.to_thread(
        commit_start,
        runtime,
        user,
        project_id,
        idempotency_key,
        correlation_id,
        with_search_attributes,
    )
    try:
        client = await get_client()
        if committed.before is P.WORKFLOW_CREATED:
            status = await service.pipeline_status(client, project_id)
            if status is None or status.failed_stage is not service.PipelineStage.BUILD_SCHEMA_SQL:
                raise service.PipelineNotStartable(committed.before)
            return await service.restart_pipeline(
                client,
                sessions,
                committed.pipeline_input,
                with_search_attributes=with_search_attributes,
            )
        return await service.start_pipeline(
            client,
            sessions,
            committed.pipeline_input,
            with_search_attributes=with_search_attributes,
        )
    except PipelineRunning:
        raise  # a start already owns the deterministic id: harmless, the state it moved stands
    except (OrchestratorUnavailable, service.PipelineNotStartable) as exc:
        await asyncio.to_thread(compensate_start, runtime, user, project_id, committed)
        if isinstance(exc, OrchestratorUnavailable):
            raise service.TemporalUnavailable() from None
        raise
