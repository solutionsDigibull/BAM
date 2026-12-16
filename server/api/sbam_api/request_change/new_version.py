"""POST W/request-change/new-version (#872, WG-30, ADR 0032 decision 5): a new PATCH version of a
frozen Workflow from its QUEUED change notes.

A note on a frozen or Staging Workflow is QUEUED (#767): no build waits for it. This route opens
the next PATCH version for every Sub-Skill a QUEUED note names and runs it:

1. checks (nothing written on a refusal): 404 for another tenant, an unassigned FDE or a Workflow
   outside the project; 409 `NOT_FROZEN` unless the Workflow is FROZEN; 409 when the current
   version has no QUEUED note; 409 `NOT_FROZEN` for a named Sub-Skill that is not FROZEN;
2. one transaction, audited through the state-machine service:
   * each named Sub-Skill `start_patch_version` (FROZEN -> DRAFT), `validation_passed`
     (DRAFT -> VALID: its ISATVON is unchanged, only its code is to change) and `generate`
     (VALID -> BUILDING), as Generate does;
   * each of their Macro Skills and the Workflow `start_patch_version` (FROZEN -> BUILDING);
   * the notes become REBUILDING (the coder gets their text as data) and one
     `WORKFLOW_PATCH_STARTED` row names the version the freeze will write;
3. the project's ProjectPipeline is restarted at BUILD_SCHEMA_SQL with the named Sub-Skills chosen
   and every other one already certified (it stays FROZEN: a certified child of the new version).
   The build, the gates, the tests, the certification and the freeze run as for the first
   version; Commit (#766) then replaces the Staging entry and deployment.

The frozen version's rows and files are never written: "superseded" is derived from the newer
version (#132). A repeated `Idempotency-Key` answers the run it started.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Final

from sbam_contracts.api import ErrorCode
from sbam_contracts.pipeline import Generate, PipelineInput, PipelineStage, ResumeState
from sbam_contracts.request_change import ChangeNoteStatus
from sbam_contracts.runs import Run
from sbam_contracts.state_machines import Actor, AgentState, SubSkillState, WorkflowState
from sqlalchemy.orm import Session, sessionmaker
from temporalio.client import Client

from sbam_api.audit.repository import find_by_key, record
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError, not_found
from sbam_api.core.ids import uuid7
from sbam_api.core.logging import correlation_id_var
from sbam_api.core.offload import session_scope
from sbam_api.isatvon.models import MacroSkill, SubSkill
from sbam_api.isatvon.repository import MacroSkillRepository, SubSkillRepository
from sbam_api.pipeline.service import PendingRun, TemporalUnavailable, restart_pipeline
from sbam_api.request_change import notes
from sbam_api.state_machine import SYSTEM_ACTOR_ID, TransitionCommand, apply_transition
from sbam_api.temporal.client import OrchestratorUnavailable
from sbam_api.temporal.repository import TemporalRunRepository, to_run
from sbam_api.versioning import numbers
from sbam_api.versioning.freezer import PATCH_STARTED
from sbam_api.versioning.repository import WorkflowVersionRepository
from sbam_api.versioning.service import not_frozen
from sbam_api.workflows.models import Workflow
from sbam_api.workflows.repository import WorkflowRepository

KEY_PREFIX: Final = "request-change-new-version:"


def nothing_queued() -> ApiError:
    return ApiError(
        409,
        ErrorCode.CONFLICT,
        "No queued change notes",
        "This version has no queued Request change note to build a new version from.",
    )


def _prior(
    session: Session, user: CurrentUser, project_id: uuid.UUID, workflow_id: uuid.UUID, key: str
) -> Run | None:
    ctx = user.context(project_id)
    prior = find_by_key(session, ctx.tenant_id, "workflow", str(workflow_id), KEY_PREFIX + key)
    if prior is None or not prior.after or "run_id" not in prior.after:
        return None
    row = TemporalRunRepository(session, ctx).get(uuid.UUID(prior.after["run_id"]))
    return to_run(row) if row is not None else None


def _open(
    session: Session,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    key: str,
    correlation_id: str,
) -> tuple[str, list[uuid.UUID], list[uuid.UUID]]:
    """Checks, then every transition and note outcome (flushed, not committed).
    Returns (next version, the Sub-Skills to build, every other Sub-Skill of the Workflow)."""
    ctx = user.context(project_id)
    workflow: Workflow | None = WorkflowRepository(session, ctx).get_for_update(workflow_id)
    if workflow is None:
        raise not_found()
    if workflow.state != WorkflowState.FROZEN.value:
        raise not_frozen("The Workflow", workflow.state)
    queued = [
        n
        for n in notes.notes_of(session, ctx.tenant_id, workflow_id, workflow.version)
        if n.status is ChangeNoteStatus.QUEUED
    ]
    if not queued:
        raise nothing_queued()
    named = list(dict.fromkeys(n.sub_skill_id for n in queued))
    repo = SubSkillRepository(session, ctx)
    subs: list[SubSkill] = []
    for sub_id in named:
        sub = repo.get_for_update(sub_id)
        if sub is None or sub.workflow_id != workflow_id:
            raise not_found()
        if sub.state != SubSkillState.FROZEN.value:
            raise not_frozen(f"Sub-Skill {sub.skill_id}", sub.state)
        subs.append(sub)
    taken = [r.version for r in WorkflowVersionRepository(session, ctx).of_workflow(workflow_id)]
    base = max(map(numbers.parse, taken)) if taken else numbers.parse(workflow.version)
    upcoming = str(numbers.next_patch(base))
    actor = str(user.user_id)

    def move(model: type, entity_id: uuid.UUID, event: str, by: Actor, by_id: str) -> None:
        apply_transition(
            session,
            ctx,
            TransitionCommand(
                model=model,
                entity_id=entity_id,
                event=event,
                actor=by,
                actor_id=by_id,
                correlation_id=correlation_id,
                idempotency_key=f"patch-notes:{key}:{entity_id}:{event}",
            ),
        )

    macros = MacroSkillRepository(session, ctx)
    reopened: set[uuid.UUID] = set()
    for sub in subs:
        move(SubSkill, sub.id, "start_patch_version", Actor.FDE, actor)
        move(SubSkill, sub.id, "validation_passed", Actor.SYSTEM, SYSTEM_ACTOR_ID)
        move(SubSkill, sub.id, "generate", Actor.FDE, actor)
        macro: MacroSkill | None = macros.get(sub.macro_skill_id)
        frozen = macro is not None and macro.state == AgentState.FROZEN.value
        if macro is not None and frozen and macro.id not in reopened:
            move(MacroSkill, macro.id, "start_patch_version", Actor.SYSTEM, SYSTEM_ACTOR_ID)
            reopened.add(macro.id)
    move(Workflow, workflow.id, "start_patch_version", Actor.FDE, actor)
    for note in queued:
        notes.record_patch_outcome(
            session,
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            note_id=note.id,
            version=upcoming,
            actor_id=actor,
            correlation_id=correlation_id,
        )
    record(
        session,
        tenant_id=ctx.tenant_id,
        actor_id=actor,
        action=PATCH_STARTED,
        entity_type="workflow",
        entity_id=str(workflow_id),
        correlation_id=correlation_id,
        after={
            "sub_skill_ids": [str(s.id) for s in subs],
            "next_version": upcoming,
            "change_reason": f"Request change: {len(queued)} note(s) on {len(subs)} Sub-Skill(s)",
            "note_ids": [str(n.id) for n in queued],
        },
        idempotency_key=f"{PATCH_STARTED}:notes:{key}",
    )
    session.flush()
    others = [s.id for s in repo.of_workflow(workflow_id) if s.id not in set(named)]
    return upcoming, named, others


def _commit(
    session: Session,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    run: Run | PendingRun,
    version: str,
    key: str,
    correlation_id: str,
    resume: tuple[list[uuid.UUID], list[uuid.UUID]] | None = None,
    *,
    commit: bool = True,
) -> None:
    ctx = user.context(project_id)
    extra: dict[str, object] = {}
    if resume is not None:  # joined command: what a sweep needs to re-drive the same replace
        extra = {
            "project_id": str(project_id),
            "workflow_id": str(workflow_id),
            "build": [str(i) for i in resume[0]],
            "certified": [str(i) for i in resume[1]],
            "key": key,
        }
    record(
        session,
        tenant_id=ctx.tenant_id,
        actor_id=str(user.user_id),
        action="REQUEST_CHANGE_NEW_VERSION",
        entity_type="workflow",
        entity_id=str(workflow_id),
        correlation_id=correlation_id,
        after={"run_id": str(run.id), "next_version": version, **extra},
        idempotency_key=KEY_PREFIX + key,
    )
    if commit:
        session.commit()


def pipeline_input_for(
    tenant_id: uuid.UUID,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    run_id: uuid.UUID,
    correlation_id: str,
    actor_id: str,
    key: str,
    build: list[uuid.UUID],
    certified: list[uuid.UUID],
) -> PipelineInput:
    """The ProjectPipeline restart of a new PATCH version (the sweep rebuilds it from the audit)."""
    return PipelineInput(
        tenant_id=tenant_id,
        project_id=project_id,
        run_id=run_id,
        correlation_id=correlation_id,
        actor_id=actor_id,
        resume=ResumeState(
            stage=PipelineStage.BUILD_SCHEMA_SQL,
            workflow_id=workflow_id,
            sub_skill_ids=[*build, *certified],
            certified=certified,
            generate=Generate(sub_skill_ids=build, idempotency_key=key, actor_id=actor_id),
        ),
    )


async def open_new_version(
    sessions: sessionmaker[Session],
    get_client: Callable[[], Awaitable[Client]],
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    key: str,
) -> Run:
    correlation_id = correlation_id_var.get() or str(uuid7())
    async with session_scope(sessions) as session:
        replay = await asyncio.to_thread(_prior, session, user, project_id, workflow_id, key)
        if replay is not None:
            return replay
        version, build, certified = await asyncio.to_thread(
            _open, session, user, project_id, workflow_id, key, correlation_id
        )
        ctx = user.context(project_id)
        pipeline_input = PipelineInput(
            tenant_id=ctx.tenant_id,
            project_id=project_id,
            run_id=uuid7(),
            correlation_id=correlation_id,
            actor_id=str(user.user_id),
            resume=ResumeState(
                stage=PipelineStage.BUILD_SCHEMA_SQL,
                workflow_id=workflow_id,
                sub_skill_ids=[*build, *certified],
                certified=certified,
                generate=Generate(
                    sub_skill_ids=build, idempotency_key=key, actor_id=str(user.user_id)
                ),
            ),
        )
        try:
            client = await get_client()
            run = await restart_pipeline(
                client,
                sessions,
                pipeline_input,
                also_restartable=frozenset({PipelineStage.DONE}),
            )
        except OrchestratorUnavailable:
            raise TemporalUnavailable() from None
        await asyncio.to_thread(
            _commit, session, user, project_id, workflow_id, run, version, key, correlation_id
        )
        return run
