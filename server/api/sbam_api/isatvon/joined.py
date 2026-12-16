# ruff: noqa: E501
"""Workbench breakdown edits on the joined command (FDE role, tenant-context lease).

Editing a Sub-Skill / Macro Skill and deleting a Sub-Skill write business rows, the edit log and the
audit trail, so they are commands: a revoked session can no longer edit. The assignment and the active
project are re-verified IN the transaction (member FOR SHARE, then project FOR SHARE). The edit
functions are already `apply_*`-shaped (they do not commit); the joined command owns the one commit.
The result is returned as plain values so the route sets its ETag header. Not mounted by default
(`app.state.joined_commands`)."""

import uuid
from collections.abc import Callable
from typing import Any, cast

from sbam_contracts.isatvon_macros import MacroSkillOut
from sbam_contracts.isatvon_workbench import SubSkillPatch, WorkbenchSubSkill
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.isatvon import edits
from sbam_api.isatvon.tree import workbench_row
from sbam_api.projects.joined import require_fde_active


def _run[T](
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    command: str,
    payload: list[Any],
    key: str | None,
    work: Callable[[Session], T],
) -> T:
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> Any:
        require_fde_active(session, user, project_id)
        with operation_correlation(operation), edits.conflicts_are_409():
            return work(session)

    return cast(
        T,
        run_joined(
            runtime,
            user,
            business,
            command=command,
            payload=payload,
            key=operation,
            role=SessionRole.FDE,
        ),
    )


def edit_sub_skill_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    sub_id: uuid.UUID,
    body: SubSkillPatch,
    if_match: str | None,
    key: str | None,
) -> tuple[WorkbenchSubSkill, str]:
    def work(session: Session) -> tuple[WorkbenchSubSkill, str]:
        sub = edits.edit_sub_skill(session, user, project_id, workflow_id, sub_id, body, if_match)
        return workbench_row(sub), sub.content_sha256

    return _run(
        runtime, user, project_id, "isatvon_sub_skill_edit",
        [str(project_id), str(workflow_id), str(sub_id), body.model_dump(mode="json"), if_match],
        key, work,
    )  # fmt: skip


def delete_sub_skill_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    sub_id: uuid.UUID,
    if_match: str | None,
    key: str | None,
) -> None:
    def work(session: Session) -> None:
        edits.delete_sub_skill(session, user, project_id, workflow_id, sub_id, if_match)

    _run(
        runtime, user, project_id, "isatvon_sub_skill_delete",
        [str(project_id), str(workflow_id), str(sub_id), if_match],
        key, work,
    )  # fmt: skip


def edit_macro_skill_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    macro_id: uuid.UUID,
    body: Any,
    if_match: str | None,
    key: str | None,
) -> tuple[MacroSkillOut, int]:
    def work(session: Session) -> tuple[MacroSkillOut, int]:
        macro = edits.edit_macro_skill(
            session, user, project_id, workflow_id, macro_id, body, if_match
        )
        return MacroSkillOut.model_validate(macro, from_attributes=True), macro.row_version

    return _run(
        runtime, user, project_id, "isatvon_macro_skill_edit",
        [str(project_id), str(workflow_id), str(macro_id), body.model_dump(mode="json"), if_match],
        key, work,
    )  # fmt: skip


# Compensation by the state a Sub-Skill LEFT when its signal command moved it to BUILDING: the system event that
# returns it there (all are BUILDING -> X, actor SYSTEM in the Sub-Skill machine).
RETURN_EVENT = {
    "VALID": "build_aborted",
    "NEEDS_FDE_REVIEW": "generation_failed",
    "DEPENDENCY_FAILED": "dependency_missing",
    "BUILD_ERROR": "template_error",
}


async def _signal_command(
    runtime: JoinedCommandRuntime,
    sessions: Any,
    get_client: Any,
    user: CurrentUser,
    project_id: uuid.UUID,
    workflow_id: uuid.UUID,
    sub_skill_ids: list[uuid.UUID],
    key: str | None,
    *,
    module: Any,  # isatvon.generate or isatvon.rebuild (the legacy `_check/_prior/_pipeline_run/KEY_PREFIX`)
    action: str,
    enter: Any,  # (session, user, project_id, chosen, correlation_id) -> None
    signal_name: str,
    signal_model: Any,
    expect_stage: Any,
    command: str,
) -> Any:
    """SIGNAL template. ONE joined command commits the Sub-Skills' moves to BUILDING, the `action` audit (carrying
    the server-generated `signal_key`, the chosen ids, the state each LEFT, and the actor), the lease and the
    journal. AFTER it, with no lock held, the signal goes to the waiting pipeline. A signal that cannot be
    delivered is settled by the WORKFLOW (`pipeline.signals.settle`): applied => the command stands; not applied
    => the Sub-Skills return to their prior state by a compensating command; unreachable => left committed for
    `sbam_workers.mirror.resend_orphan_signals` (idempotent re-send on the same key, bounded, then withdraw).
    """
    import asyncio

    from sbam_contracts.state_machines import Actor

    from sbam_api.audit.repository import record
    from sbam_api.core.ids import uuid7
    from sbam_api.core.logging import correlation_id_var
    from sbam_api.core.offload import session_scope
    from sbam_api.isatvon.models import SubSkill
    from sbam_api.pipeline import signals
    from sbam_api.pipeline.service import PipelineNotWaiting, TemporalUnavailable, signal_pipeline
    from sbam_api.state_machine import TransitionCommand, apply_transition
    from sbam_api.temporal.client import OrchestratorUnavailable

    ctx = user.context(project_id)
    correlation_id = correlation_id_var.get() or str(uuid7())
    if key:
        async with session_scope(sessions) as look:
            replay = await asyncio.to_thread(
                module._prior, look, user, project_id, workflow_id, key
            )
        if replay is not None:
            return replay
    signal_key = str(uuid7())
    operation = key or "op-" + uuid.uuid4().hex

    def commit(session: Session) -> tuple[Any, list[uuid.UUID], dict[str, str]]:
        require_fde_active(session, user, project_id)
        with operation_correlation(operation):
            wanted, chosen = module._check(session, user, project_id, workflow_id, sub_skill_ids)
            run = module._pipeline_run(session, user, project_id)
            prior = {str(s.id): str(s.state) for s in chosen}  # before the move
            enter(session, user, project_id, chosen, correlation_id)
            record(
                session,
                tenant_id=ctx.tenant_id,
                actor_id=str(user.user_id),
                action=action,
                entity_type="workflow",
                entity_id=str(workflow_id),
                correlation_id=correlation_id,
                after={
                    "run_id": str(run.id),
                    "sub_skill_ids": [str(i) for i in wanted],
                    "chosen": [str(s.id) for s in chosen],
                    "prior": prior,
                    "signal_key": signal_key,
                    "project_id": str(project_id),
                },
                idempotency_key=module.KEY_PREFIX + key if key else None,
            )
            return run, wanted, prior

    run, wanted, prior = await asyncio.to_thread(
        run_joined, runtime, user, commit,
        command=command, payload=[str(project_id), str(workflow_id), [str(i) for i in sub_skill_ids]],
        key=operation, role=SessionRole.FDE,
    )  # fmt: skip
    signal = signal_model(
        sub_skill_ids=wanted, idempotency_key=signal_key, actor_id=str(user.user_id)
    )
    try:
        client = await get_client()
        await signal_pipeline(client, project_id, signal_name, signal, expect_stage=expect_stage)
        return run
    except (PipelineNotWaiting, OrchestratorUnavailable) as failure:
        fate = signals.Fate.UNKNOWN
        try:
            fate = await signals.settle(await get_client(), project_id, signal_key)
        except OrchestratorUnavailable:
            pass
        if fate is signals.Fate.APPLIED:
            return run  # it was taken after all: the command stands
        if fate is signals.Fate.NOT_APPLIED:

            def compensate(session: Session) -> None:
                with operation_correlation(operation):
                    for sub_id, was in prior.items():
                        apply_transition(
                            session, ctx,
                            TransitionCommand(
                                model=SubSkill, entity_id=uuid.UUID(sub_id), event=RETURN_EVENT[was],
                                actor=Actor.SYSTEM, actor_id="SYSTEM", correlation_id=operation,
                                idempotency_key=f"{signal_key}:signal_withdrawn:{sub_id}",
                            ),
                        )  # fmt: skip

            await asyncio.to_thread(
                run_joined, runtime, user, compensate,
                command=command + "_compensate", payload=[str(project_id), signal_key],
                key="op-" + uuid.uuid4().hex, role=SessionRole.FDE,
            )  # fmt: skip
        # UNKNOWN: left committed; the sweep settles it. The caller is told to retry.
        if isinstance(failure, OrchestratorUnavailable):
            raise TemporalUnavailable() from None
        raise


async def generate_via_runtime(
    runtime: JoinedCommandRuntime, sessions: Any, get_client: Any, user: CurrentUser,
    project_id: uuid.UUID, workflow_id: uuid.UUID, sub_skill_ids: list[uuid.UUID], key: str | None,
) -> Any:  # fmt: skip
    from sbam_contracts.pipeline import Generate, PipelineStage

    from sbam_api.isatvon import generate as gen

    return await _signal_command(
        runtime, sessions, get_client, user, project_id, workflow_id, sub_skill_ids, key,
        module=gen, action=gen.GENERATE_REQUESTED, enter=gen._enter_building, signal_name="generate",
        signal_model=Generate, expect_stage=PipelineStage.WAIT_GENERATE, command="isatvon_generate",
    )  # fmt: skip


async def rebuild_via_runtime(
    runtime: JoinedCommandRuntime, sessions: Any, get_client: Any, user: CurrentUser,
    project_id: uuid.UUID, workflow_id: uuid.UUID, sub_skill_ids: list[uuid.UUID], key: str | None,
) -> Any:  # fmt: skip
    from sbam_contracts.pipeline import PipelineStage, RebuildSubSkills

    from sbam_api.isatvon import rebuild as reb

    return await _signal_command(
        runtime, sessions, get_client, user, project_id, workflow_id, sub_skill_ids, key,
        module=reb, action=reb.REBUILD_REQUESTED, enter=reb._retry, signal_name="rebuild_subskills",
        signal_model=RebuildSubSkills, expect_stage=PipelineStage.WAIT_REBUILD, command="isatvon_rebuild",
    )  # fmt: skip


async def regenerate_via_runtime(
    runtime: JoinedCommandRuntime, sessions: Any, get_client: Any, user: CurrentUser,
    project_id: uuid.UUID, workflow_id: uuid.UUID, entity_id: uuid.UUID, hint: str | None,
    *, is_sub: bool, key: str | None, with_search_attributes: bool = True,
) -> Any:  # fmt: skip
    """START template for Macro / Sub-Skill regeneration. The run id is generated BEFORE the commit; ONE joined
    command commits the `ISATVON_REGENERATE_STARTED` audit (run id, target, workflow) + lease + journal. The API
    moves no state (the `IsatvonRegenerate` workflow does the work), so a lost start leaves nothing stuck. The
    workflow starts OUTSIDE the lock under its deterministic id with `conflict=FAIL`. A rejected start (already
    running / orchestrator down) is settled by an `ISATVON_REGENERATE_START_FAILED` marker so the sweep never
    starts it later behind the FDE's back; a crash in the gap is re-driven by
    `sbam_workers.mirror.start_orphan_isatvon_regenerates` (bounded)."""
    import asyncio

    from temporalio.common import WorkflowIDConflictPolicy

    from sbam_api.audit.repository import record
    from sbam_api.core.ids import uuid7
    from sbam_api.core.logging import correlation_id_var
    from sbam_api.core.offload import session_scope
    from sbam_api.isatvon import regenerate as rg
    from sbam_api.pipeline.service import PendingRun, TemporalUnavailable
    from sbam_api.sow.regenerate import clean_hint
    from sbam_api.temporal.client import OrchestratorUnavailable
    from sbam_api.temporal.service import PipelineRunning, start_run

    correlation_id = correlation_id_var.get() or str(uuid7())
    hint = clean_hint(hint)
    if key:
        async with session_scope(sessions) as look:
            replay = await asyncio.to_thread(
                rg._prior, look, user, project_id, workflow_id, entity_id, key, is_sub=is_sub
            )
        if replay is not None:
            return replay
    operation = key or "op-" + uuid.uuid4().hex
    run_id = uuid7()

    def commit(session: Session) -> Any:
        require_fde_active(session, user, project_id)
        with operation_correlation(operation):
            macro_id, sub_id, tenant_id = rg._check(
                session, user, project_id, workflow_id, entity_id, is_sub
            )
            spec = rg.regenerate_spec(
                tenant_id,
                project_id,
                workflow_id,
                macro_id,
                sub_id,
                hint,
                correlation_id,
                str(user.user_id),
                run_id,
            )

            pending = PendingRun(id=run_id, temporal_workflow_id=spec.workflow_id)
            rg._commit(
                session,
                user,
                project_id,
                macro_id,
                sub_id,
                pending,
                hint,
                key,
                correlation_id,
                workflow_id,
                commit=False,
            )
            return spec, macro_id

    spec, macro_id = await asyncio.to_thread(
        run_joined, runtime, user, commit,
        command="isatvon_regenerate", payload=[str(project_id), str(workflow_id), str(entity_id), hint, is_sub],
        key=operation, role=SessionRole.FDE, commit_as_flush=True,
    )  # fmt: skip

    def settle_failed(reason: str) -> Any:
        def mark(session: Session) -> None:
            with operation_correlation(operation):
                record(
                    session, tenant_id=spec.input.tenant_id, actor_id="SYSTEM", action=rg.START_FAILED,
                    entity_type="macro_skill", entity_id=str(macro_id), correlation_id=operation,
                    after={"run_id": str(run_id), "reason": reason},
                    idempotency_key=f"{run_id}:start_rejected",
                )  # fmt: skip

        return asyncio.to_thread(
            run_joined, runtime, user, mark, command="isatvon_regenerate_compensate",
            payload=[str(project_id), str(run_id)], key="op-" + uuid.uuid4().hex, role=SessionRole.FDE,
            commit_as_flush=True,
        )  # fmt: skip

    try:
        client = await get_client()
        return await start_run(
            client, sessions, spec, with_search_attributes=with_search_attributes,
            conflict=WorkflowIDConflictPolicy.FAIL,
        )  # fmt: skip
    except PipelineRunning:
        await settle_failed("already running")
        raise rg._running() from None
    except OrchestratorUnavailable:
        await settle_failed("orchestrator unavailable")
        raise TemporalUnavailable() from None
