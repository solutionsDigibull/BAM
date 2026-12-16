# ruff: noqa: E501
"""Request change (the FDE's note on generated code) on the joined command (FDE role).

START template, with the start made conditional by the live build. ONE joined command commits the note (the
`REQUEST_CHANGE_NOTE` audit carrying the request key; the 10-note limit and the replay are decided inside it) with
the lease and the journal. AFTER it, with no lock held, the note's fate is decided against the live build:
no waiting build => QUEUED; a waiting build => `RequestChangeApply` starts under its deterministic id with
`conflict=FAIL`; a refused or unreachable start => PARKED (the FDE sends the note again). Each outcome is its
own joined command (`REQUEST_CHANGE_OUTCOME`, first outcome wins). A crash between the commit and the outcome
leaves the note PROCESSING; `sbam_workers.mirror.park_orphan_notes` parks it once the apply workflow is not
running (nothing is started by the sweep: the start depends on the live build, so the FDE re-sends).
"""

import asyncio
import uuid
from typing import Any

from sbam_contracts.request_change import (
    REQUEST_CHANGE_APPLY,
    ChangeNote,
    ChangeNoteStatus,
    RequestChangeAccepted,
    RequestChangeCreate,
    RequestChangeInput,
    request_change_workflow_id,
)
from sbam_contracts.runs import Run, SubjectType, TaskQueue
from sbam_contracts.state_machines import SubSkillState
from sqlalchemy.orm import Session
from temporalio.common import WorkflowIDConflictPolicy

from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import not_found
from sbam_api.core.ids import uuid7
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import correlation_id_var, operation_correlation
from sbam_api.core.offload import session_scope
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.pipeline.service import PendingRun, TemporalUnavailable
from sbam_api.projects.joined import require_fde_active
from sbam_api.request_change import notes, service
from sbam_api.temporal.client import OrchestratorUnavailable
from sbam_api.temporal.service import PipelineRunning, StartSpec, start_run


async def request_change_via_runtime(
    runtime: JoinedCommandRuntime,
    sessions: Any,
    get_client: Any,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: RequestChangeCreate,
    key: str,
) -> RequestChangeAccepted:
    correlation_id = correlation_id_var.get() or str(uuid7())
    async with session_scope(sessions) as look:
        replay = await asyncio.to_thread(
            service._replay, look, user, project_id, workflow_id, body, key
        )
    if replay is not None:
        return RequestChangeAccepted(note=replay)

    def commit(session: Session) -> tuple[ChangeNote, bool, uuid.UUID]:
        require_fde_active(session, user, project_id)
        with operation_correlation(key):
            return service.store_note(
                session, user, project_id, workflow_id, body, key, correlation_id
            )

    note, is_new, tenant_id = await asyncio.to_thread(
        run_joined, runtime, user, commit,
        command="request_change_note", payload=[str(project_id), str(workflow_id), body.model_dump(mode="json")],
        key=key, role=SessionRole.FDE,
    )  # fmt: skip
    if not is_new:
        return RequestChangeAccepted(note=note)

    async def settle(status: ChangeNoteStatus, reason: str) -> ChangeNote:
        def outcome(session: Session) -> ChangeNote:
            with operation_correlation(key):
                notes.record_outcome(
                    session,
                    tenant_id=tenant_id,
                    workflow_id=workflow_id,
                    note_id=note.id,
                    status=status,
                    reason=reason,
                    correlation_id=correlation_id,
                )
                session.flush()
                found = notes.get_note(
                    session, tenant_id, workflow_id, note.workflow_version, note.id
                )
                if found is None:
                    raise not_found()
                return found

        return await asyncio.to_thread(
            run_joined, runtime, user, outcome, command="request_change_outcome",
            payload=[str(project_id), str(note.id), status.value], key="op-" + uuid.uuid4().hex,
            role=SessionRole.FDE,
        )  # fmt: skip

    state = await asyncio.to_thread(
        service._sub_state, sessions, user, project_id, body.sub_skill_id
    )
    if state != SubSkillState.NEEDS_FDE_REVIEW.value:
        return RequestChangeAccepted(
            note=await settle(ChangeNoteStatus.QUEUED, service.NOT_WAITING)
        )
    try:
        client = await get_client()
        build_id = await service._waiting_build(
            client, tenant_id, project_id, workflow_id, body.sub_skill_id
        )
    except OrchestratorUnavailable:
        await settle(ChangeNoteStatus.PARKED, service.UNAVAILABLE)
        raise TemporalUnavailable() from None
    if build_id is None:
        return RequestChangeAccepted(
            note=await settle(ChangeNoteStatus.QUEUED, service.NOT_WAITING)
        )
    spec = StartSpec(
        workflow=REQUEST_CHANGE_APPLY,
        workflow_id=request_change_workflow_id(workflow_id),
        queue=TaskQueue.LLM,
        subject_type=SubjectType.SUB_SKILL,
        subject_id=body.sub_skill_id,
        stage="request_change",
        input=RequestChangeInput(
            tenant_id=tenant_id, project_id=project_id, run_id=uuid7(), correlation_id=correlation_id,
            workflow_id=workflow_id, sub_skill_id=body.sub_skill_id, note_id=note.id,
            build_workflow_id=build_id, actor_id=str(user.user_id),
        ),
    )  # fmt: skip
    try:
        run: Run = await start_run(client, sessions, spec, conflict=WorkflowIDConflictPolicy.FAIL)
    except PipelineRunning:
        await settle(ChangeNoteStatus.PARKED, service.BUSY)
        raise service._running() from None
    except OrchestratorUnavailable:
        await settle(ChangeNoteStatus.PARKED, service.UNAVAILABLE)
        raise TemporalUnavailable() from None
    return RequestChangeAccepted(note=note, run=run)


async def new_version_via_runtime(
    runtime: JoinedCommandRuntime, sessions: Any, get_client: Any, user: CurrentUser,
    project_id: uuid.UUID, workflow_id: uuid.UUID, key: str,
) -> Run:  # fmt: skip
    """COMMIT-FIRST IRREVERSIBLE-DECISION variant, replace-start sub-case. Opening the PATCH version moves the
    Workflow, the named Sub-Skills and their macros out of FROZEN (no event reverses that), so it is never rolled
    back. ONE joined command commits those moves, the note outcomes, `WORKFLOW_PATCH_STARTED`, the
    `REQUEST_CHANGE_NEW_VERSION` audit (server run id + everything needed to rebuild the restart) + lease +
    journal. The project pipeline is then REPLACED OUTSIDE the lock by ONE Temporal call: start under the
    deterministic id with `TERMINATE_EXISTING` (terminate-old and start-new are a single server-side step, so a
    crash can never leave the project without a pipeline). A refused start leaves the patch open (503; a re-press
    is 409 NOT_FROZEN): `sbam_workers.mirror.redrive_orphan_new_versions` re-drives the SAME idempotent replace
    (bounded), then audits `REQUEST_CHANGE_NEW_VERSION_ABANDONED` and returns the Sub-Skills to VALID so the
    open-patch flow (`POST W/patch/generate`, #990) is the FDE's recovery terminal."""
    from sbam_contracts.pipeline import PipelineStage

    from sbam_api.pipeline.service import (
        RESTARTABLE,
        PipelineBusy,
        pipeline_spec,
        pipeline_status,
    )
    from sbam_api.request_change import new_version as nv

    correlation_id = correlation_id_var.get() or str(uuid7())
    async with session_scope(sessions) as look:
        replay = await asyncio.to_thread(nv._prior, look, user, project_id, workflow_id, key)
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

    def commit(session: Session) -> tuple[str, list[uuid.UUID], list[uuid.UUID]]:
        require_fde_active(session, user, project_id)
        with operation_correlation(key):
            version, build, certified = nv._open(
                session, user, project_id, workflow_id, key, correlation_id
            )
            pending = PendingRun(id=run_id, temporal_workflow_id=f"pipeline-{project_id}")
            nv._commit(
                session,
                user,
                project_id,
                workflow_id,
                pending,
                version,
                key,
                correlation_id,
                (build, certified),
                commit=False,
            )
            return version, build, certified

    _version, build, certified = await asyncio.to_thread(
        run_joined, runtime, user, commit,
        command="request_change_new_version", payload=[str(project_id), str(workflow_id)],
        key=key, role=SessionRole.FDE, commit_as_flush=True,
    )  # fmt: skip
    ctx = user.context(project_id)
    spec = pipeline_spec(
        nv.pipeline_input_for(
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
        )  # fmt: skip
    except (OrchestratorUnavailable, PipelineRunning):
        # NEVER rolled back: the patch is open; the sweep re-drives the same replace
        raise TemporalUnavailable() from None
