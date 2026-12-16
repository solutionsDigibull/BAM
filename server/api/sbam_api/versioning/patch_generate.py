"""An open PATCH version that waits for the FDE's edit, and its Generate (#990, decision (b)).

`POST W/sub-skills/{sub}/new-version` (#132) opens the next PATCH of a frozen Workflow: the
Sub-Skill goes back to DRAFT and the Workflow to BUILDING, so its meaning can change. Until it is
generated the patch is **open**: the newest `WORKFLOW_PATCH_STARTED` row names a version that is not
frozen yet, and the Sub-Skills it reopened are still DRAFT, VALID or INVALID.

* `open_patch`: those Sub-Skills, or None. The ISATVON grid lets the FDE edit exactly them while
  the Workflow is BUILDING for the patch (`isatvon.edits.editable_workflow`).
* `POST W/patch/generate` (`start`): every reopened Sub-Skill is validated (a DRAFT the FDE never
  edited is validated now: `validation_passed` / `validation_failed`), all must be VALID (409 with
  the ones that are not), then they go VALID -> BUILDING (`generate`) and the ProjectPipeline is
  restarted at BUILD_SCHEMA_SQL with them chosen and every other Sub-Skill certified, as #872 does.
  The build, the tests, the certification and the freeze run again; Commit then replaces Staging.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import Final

from sbam_contracts.api import ErrorCode
from sbam_contracts.isatvon14 import DEFAULT_LIBRARY_REGISTRY, validate_sub_skill
from sbam_contracts.pipeline import Generate, PipelineInput, PipelineStage, ResumeState
from sbam_contracts.runs import Run
from sbam_contracts.state_machines import Actor, SubSkillState, WorkflowState
from sqlalchemy.orm import Session, sessionmaker
from temporalio.client import Client

from sbam_api.audit.repository import entity_history, find_by_key, record
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError, not_found
from sbam_api.core.ids import uuid7
from sbam_api.core.logging import correlation_id_var
from sbam_api.core.offload import session_scope
from sbam_api.db.repository import TenantContext
from sbam_api.isatvon.models import SubSkill
from sbam_api.isatvon.repository import MacroSkillRepository, SubSkillRepository
from sbam_api.pipeline.service import PendingRun, TemporalUnavailable, restart_pipeline
from sbam_api.state_machine import SYSTEM_ACTOR_ID, TransitionCommand, apply_transition
from sbam_api.temporal.client import OrchestratorUnavailable
from sbam_api.temporal.repository import TemporalRunRepository, to_run
from sbam_api.versioning.freezer import PATCH_STARTED
from sbam_api.versioning.repository import WorkflowVersionRepository
from sbam_api.workflows.models import Workflow
from sbam_api.workflows.repository import WorkflowRepository

KEY_PREFIX: Final = "patch-generate:"
GENERATED: Final = "WORKFLOW_PATCH_GENERATED"  # audit: {run_id, next_version, sub_skill_ids}
_WAITING = frozenset(
    {SubSkillState.DRAFT.value, SubSkillState.VALID.value, SubSkillState.INVALID.value}
)


def open_patch(
    session: Session, ctx: TenantContext, workflow: Workflow
) -> tuple[str, list[uuid.UUID]] | None:
    """(next version, the Sub-Skills it reopened) of the Workflow's open patch, else None."""
    if workflow.state != WorkflowState.BUILDING.value:
        return None
    for row in reversed(entity_history(session, ctx.tenant_id, "workflow", str(workflow.id))):
        if row.action != PATCH_STARTED:
            continue
        after = row.after or {}
        version = str(after.get("next_version", ""))
        # Only now the versions table: a Workflow that never opened a patch never reads it.
        frozen = {
            r.version for r in WorkflowVersionRepository(session, ctx).of_workflow(workflow.id)
        }
        if not version or version in frozen:
            return None
        ids = after.get("sub_skill_ids") or (
            [after["sub_skill_id"]] if after.get("sub_skill_id") else []
        )
        subs = [uuid.UUID(str(i)) for i in ids]
        rows = SubSkillRepository(session, ctx)
        waiting = [s for s in subs if (r := rows.get(s)) is not None and r.state in _WAITING]
        return (version, waiting) if waiting else None
    return None


def no_open_patch() -> ApiError:
    return ApiError(
        409,
        ErrorCode.CONFLICT,
        "No open patch",
        "Open a new version of a frozen Sub-Skill first; this Workflow has no patch waiting.",
    )


def not_valid(names: list[str]) -> ApiError:
    return ApiError(
        409,
        ErrorCode.CONFLICT,
        "Sub-Skills not valid",
        "Fix them in the ISATVON grid first: " + ", ".join(sorted(names)),
    )


def _prior(session: Session, ctx: TenantContext, workflow_id: uuid.UUID, key: str) -> Run | None:
    prior = find_by_key(session, ctx.tenant_id, "workflow", str(workflow_id), KEY_PREFIX + key)
    if prior is None or not prior.after or "run_id" not in prior.after:
        return None
    row = TemporalRunRepository(session, ctx).get(uuid.UUID(prior.after["run_id"]))
    return to_run(row) if row is not None else None


def _prepare(
    session: Session,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    key: str,
    correlation_id: str,
) -> tuple[str, list[uuid.UUID], list[uuid.UUID]]:
    """Checks, the validation and the `generate` transitions (flushed, not committed).
    Returns (next version, the Sub-Skills to build, every other Sub-Skill)."""
    ctx = user.context(project_id)
    workflow: Workflow | None = WorkflowRepository(session, ctx).get_for_update(workflow_id)
    if workflow is None:
        raise not_found()
    found = open_patch(session, ctx, workflow)
    if found is None:
        raise no_open_patch()
    version, reopened = found
    categories = {
        m.id: m.macro_category for m in MacroSkillRepository(session, ctx).of_workflow(workflow_id)
    }
    repo = SubSkillRepository(session, ctx)
    actor = str(user.user_id)

    def move(sub: SubSkill, event: str, by: Actor, by_id: str) -> None:
        apply_transition(
            session,
            ctx,
            TransitionCommand(
                model=SubSkill,
                entity_id=sub.id,
                event=event,
                actor=by,
                actor_id=by_id,
                correlation_id=correlation_id,
                idempotency_key=f"{KEY_PREFIX}{key}:{sub.id}:{event}",
            ),
        )

    subs: list[SubSkill] = []
    invalid: list[str] = []
    for sub_id in reopened:
        sub = repo.get_for_update(sub_id)
        if sub is None:
            raise not_found()
        if sub.state == SubSkillState.DRAFT.value:  # never edited: validated now
            findings = validate_sub_skill(
                sub.isatvon,
                macro_category=categories.get(sub.macro_skill_id),
                library_registry=DEFAULT_LIBRARY_REGISTRY,
            )
            move(
                sub,
                "validation_failed" if findings else "validation_passed",
                Actor.SYSTEM,
                SYSTEM_ACTOR_ID,
            )
        if sub.state != SubSkillState.VALID.value:
            invalid.append(sub.skill_id)
        subs.append(sub)
    if invalid:
        session.flush()  # the validation results stay; nothing is generated
        session.commit()
        raise not_valid(invalid)
    for sub in subs:
        move(sub, "generate", Actor.FDE, actor)
    session.flush()
    chosen = {s.id for s in subs}
    others = [s.id for s in repo.of_workflow(workflow_id) if s.id not in chosen]
    return version, [s.id for s in subs], others


def _commit(
    session: Session,
    ctx: TenantContext,
    user: CurrentUser,
    workflow_id: uuid.UUID,
    run: Run | PendingRun,
    version: str,
    build: list[uuid.UUID],
    key: str,
    correlation_id: str,
    certified: list[uuid.UUID] | None = None,
    *,
    commit: bool = True,
) -> None:
    extra: dict[str, object] = {}
    if certified is not None:  # the joined command: what a sweep needs to re-drive the same replace
        extra = {
            "project_id": str(ctx.project_id),
            "workflow_id": str(workflow_id),
            "build": [str(i) for i in build],
            "certified": [str(i) for i in certified],
            "key": key,
        }
    record(
        session,
        tenant_id=ctx.tenant_id,
        actor_id=str(user.user_id),
        action=GENERATED,
        entity_type="workflow",
        entity_id=str(workflow_id),
        correlation_id=correlation_id,
        after={
            "run_id": str(run.id),
            "next_version": version,
            "sub_skill_ids": [str(s) for s in build],
            **extra,
        },
        idempotency_key=KEY_PREFIX + key,
    )
    if commit:
        session.commit()


async def start(
    sessions: sessionmaker[Session],
    get_client: Callable[[], Awaitable[Client]],
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    key: str,
) -> Run:
    correlation_id = correlation_id_var.get() or str(uuid7())
    ctx = user.context(project_id)
    async with session_scope(sessions) as session:
        replay = await asyncio.to_thread(_prior, session, ctx, workflow_id, key)
        if replay is not None:
            return replay
        version, build, certified = await asyncio.to_thread(
            _prepare, session, user, project_id, workflow_id, key, correlation_id
        )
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
                client, sessions, pipeline_input, also_restartable=frozenset({PipelineStage.DONE})
            )
        except OrchestratorUnavailable:
            raise TemporalUnavailable() from None
        await asyncio.to_thread(
            _commit, session, ctx, user, workflow_id, run, version, build, key, correlation_id
        )
        return run
