# ruff: noqa: E501
"""Start a patch version (a frozen Sub-Skill opens for change) on the joined command (FDE role).

Pure database writer (three state-machine moves + audit, no Temporal): the assignment and active project are
re-verified IN the transaction and the service's single commit is adapted to the command's. The patch key is
the caller's Idempotency-Key (`patch:{key}:*` transition keys and the audit key make a repeat a no-op). Not
mounted by default (`app.state.joined_commands`)."""

import uuid
from collections.abc import Awaitable, Callable

from sbam_contracts.runs import Run
from sbam_contracts.workflow_versions import NewVersionRequest, NewVersionStarted
from sqlalchemy.orm import Session, sessionmaker
from temporalio.client import Client

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects.joined import require_fde_active
from sbam_api.versioning import service


def start_patch_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    sub_skill_id: uuid.UUID,
    body: NewVersionRequest,
    key: str,
) -> NewVersionStarted:
    def business(session: Session) -> NewVersionStarted:
        require_fde_active(session, user, project_id)
        with operation_correlation(key):
            return service.start_patch(
                session, user, project_id, workflow_id, sub_skill_id, body, key
            )

    return run_joined(
        runtime,
        user,
        business,
        command="workflow_patch_start",
        payload=[
            str(project_id),
            str(workflow_id),
            str(sub_skill_id),
            body.model_dump(mode="json"),
        ],
        key=key,
        role=SessionRole.FDE,
        commit_as_flush=True,
    )


async def patch_generate_via_runtime(
    runtime: JoinedCommandRuntime,
    sessions: sessionmaker[Session],
    get_client: Callable[[], Awaitable[Client]],
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    key: str,
) -> Run:  # fmt: skip
    """COMMIT-FIRST IRREVERSIBLE-DECISION variant, replace-start sub-case (same shape as request-change
    new-version; see `request_change.joined.new_version_via_runtime`). ONE joined command commits the validation
    results, the Sub-Skills' VALID -> BUILDING moves, the `WORKFLOW_PATCH_GENERATED` audit (server run id +
    restart inputs), lease and journal; the project pipeline is then REPLACED by ONE Temporal call (start under
    the deterministic id, `TERMINATE_EXISTING`). A refused start leaves the patch built-for (never rolled back);
    `sbam_workers.mirror.redrive_orphan_new_versions` re-drives the same replace (bounded), then abandons: the
    Sub-Skills return to VALID and the open patch is generatable again. A patch with Sub-Skills that are not
    valid is a 409 and, under the joined command, the validation results of that attempt are not kept (the
    legacy path kept them)."""
    import asyncio

    from sbam_contracts.pipeline import PipelineStage
    from temporalio.common import WorkflowIDConflictPolicy

    from sbam_api.core.ids import uuid7
    from sbam_api.core.logging import correlation_id_var
    from sbam_api.core.offload import session_scope
    from sbam_api.pipeline.service import (
        RESTARTABLE,
        PendingRun,
        PipelineBusy,
        TemporalUnavailable,
        pipeline_spec,
        pipeline_status,
    )
    from sbam_api.request_change.new_version import pipeline_input_for
    from sbam_api.temporal.client import OrchestratorUnavailable
    from sbam_api.temporal.service import PipelineRunning, start_run
    from sbam_api.versioning import patch_generate as pg

    correlation_id = correlation_id_var.get() or str(uuid7())
    ctx = user.context(project_id)
    async with session_scope(sessions) as look:
        replay = await asyncio.to_thread(pg._prior, look, ctx, workflow_id, key)
    if replay is not None:
        return replay
    try:  # pre-flight, nothing written: a pipeline that is working is never replaced
        client = await get_client()
        status = await pipeline_status(client, project_id)
    except OrchestratorUnavailable:
        raise TemporalUnavailable() from None
    if status is not None and status.stage not in RESTARTABLE | {PipelineStage.DONE}:
        raise PipelineBusy(status.stage)
    run_id = uuid7()

    def commit(session: Session):  # type: ignore[no-untyped-def]
        require_fde_active(session, user, project_id)
        with operation_correlation(key):
            version, build, certified = pg._prepare(
                session, user, project_id, workflow_id, key, correlation_id
            )
            pending = PendingRun(id=run_id, temporal_workflow_id=f"pipeline-{project_id}")
            pg._commit(
                session,
                ctx,
                user,
                workflow_id,
                pending,
                version,
                build,
                key,
                correlation_id,
                certified,
                commit=False,
            )
            return build, certified

    build, certified = await asyncio.to_thread(
        run_joined, runtime, user, commit,
        command="workflow_patch_generate", payload=[str(project_id), str(workflow_id)],
        key=key, role=SessionRole.FDE, commit_as_flush=True,
    )  # fmt: skip
    spec = pipeline_spec(
        pipeline_input_for(
            ctx.tenant_id,
            project_id,
            workflow_id,
            run_id,
            correlation_id,
            str(user.user_id),
            key,
            build,
            certified,
        )
    )
    try:
        return await start_run(
            client, sessions, spec, conflict=WorkflowIDConflictPolicy.TERMINATE_EXISTING
        )
    except (OrchestratorUnavailable, PipelineRunning):
        raise TemporalUnavailable() from None  # NEVER rolled back: the sweep re-drives the same replace
