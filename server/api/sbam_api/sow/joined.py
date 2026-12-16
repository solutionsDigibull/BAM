# ruff: noqa: E501
"""SOW writers on the joined command (FDE role, tenant-context lease): save an edited SOW version and start a
new version (scope change). The assignment is re-verified IN the transaction (member FOR SHARE); the existing
service functions end with one `session.commit()`, adapted to a flush so the command owns the single commit
with the audit row, lease and journal. Not mounted by default (`app.state.joined_commands`)."""

import uuid
from typing import Any

from sbam_contracts.api import ErrorCode
from sbam_contracts.sow_api import SowNewVersionRequest, SowRevertRequest, SowSaveRequest
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.core.joined_command import run_joined
from sbam_api.core.logging import operation_correlation
from sbam_api.identity.joined_runtime import JoinedCommandRuntime
from sbam_api.identity.session_policy import SessionRole
from sbam_api.projects.joined import require_assigned_fde
from sbam_api.sow import versions
from sbam_api.sow.new_version import start_new_version
from sbam_api.sow.revert import revert_to_approved
from sbam_api.storage.base import StorageBackend


def _run(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    command: str,
    payload: list[Any],
    key: str | None,
    work: Any,
) -> Any:
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> Any:
        require_assigned_fde(session, user, project_id)
        with operation_correlation(operation):
            return work(session, operation)

    return run_joined(
        runtime,
        user,
        business,
        command=command,
        payload=payload,
        key=operation,
        role=SessionRole.FDE,
        commit_as_flush=True,
    )


def save_version_via_runtime(
    runtime: JoinedCommandRuntime,
    storage: StorageBackend,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: SowSaveRequest,
    if_match: str | None,
    key: str | None,
) -> versions.Saved:
    return _run(  # type: ignore[no-any-return]
        runtime, user, project_id, "sow_version_save",
        [str(project_id), body.model_dump(mode="json"), if_match], key,
        lambda s, op: versions.save(s, storage, user, project_id, body, if_match, op),
    )  # fmt: skip


def new_version_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: SowNewVersionRequest,
    key: str | None,
) -> versions.Saved:
    return _run(  # type: ignore[no-any-return]
        runtime, user, project_id, "sow_new_version",
        [str(project_id), body.model_dump(mode="json")], key,
        lambda s, op: start_new_version(s, user, project_id, body, op),
    )  # fmt: skip


def revert_via_runtime(
    runtime: JoinedCommandRuntime,
    user: CurrentUser,
    project_id: uuid.UUID,
    body: SowRevertRequest,
    key: str | None,
) -> versions.Saved:
    """Drop the open draft(s) and go back to the approved SOW: the SUPERSEDED transitions, the project's
    return to WORKFLOW_CREATED, the pointer move and the SOW_REVERTED audit commit with the lease and the
    journal, under the `sows` row lock (the existing service function, its commit adapted to a flush).
    """
    return _run(  # type: ignore[no-any-return]
        runtime, user, project_id, "sow_revert",
        [str(project_id), body.model_dump(mode="json")], key,
        lambda s, op: revert_to_approved(s, user, project_id, body, op),
    )  # fmt: skip


async def approve_via_runtime(
    runtime: JoinedCommandRuntime,
    sessions: Any,
    get_client: Any,
    user: CurrentUser,
    project_id: uuid.UUID,
    number: int,
    body: Any,
    key: str | None,
    *,
    with_search_attributes: bool = True,
) -> Any:
    """Approve = the commit-first template already: the approval (state, SOW_APPROVED audit, lease, journal)
    commits as ONE joined command; the pipeline is told AFTER, outside any lock, and `signal_sent_at` +
    `redeliver_pending` re-drive a crash in the gap (an approval never lost, never sent twice).

    The delivery bookkeeping (`claim_delivery`/`release_delivery`/`signal_sent_at`) is system state about the
    already-authorised approval, written after it by the same tenant principal, not a customer command.
    """
    import asyncio

    from sbam_api.core.ids import uuid7
    from sbam_api.core.logging import correlation_id_var
    from sbam_api.core.offload import session_scope
    from sbam_api.sow import approve

    if (user.username or "").startswith(approve.SERVICE_ACCOUNT_PREFIX):
        raise ApiError(403, ErrorCode.WRONG_PORTAL, "Approval needs a person",
                               "A SOW is approved by an FDE signed in interactively, never by a service account.")  # fmt: skip
    correlation_id = correlation_id_var.get() or str(uuid7())
    async with session_scope(sessions) as look:  # read-only, no lock: can the pipeline take it?
        replaces = await asyncio.to_thread(
            approve._would_be_scope_change, look, user, project_id, number
        )
    if replaces is not None:
        async with session_scope(sessions) as look:
            waiting = await asyncio.to_thread(approve._waiting_build, look, user, project_id)
        await approve._precheck(get_client, project_id, replaces, waiting)
    operation = key or "op-" + uuid.uuid4().hex

    def business(session: Session) -> Any:
        require_assigned_fde(session, user, project_id)
        with operation_correlation(operation):
            return approve._prepare(session, user, project_id, number, body.sha256, correlation_id)

    prepared = await asyncio.to_thread(
        run_joined, runtime, user, business,
        command="sow_approve", payload=[str(project_id), number, body.sha256],
        key=operation, role=SessionRole.FDE,
    )  # fmt: skip
    if prepared.signal:
        await approve.deliver_approval(
            sessions,
            get_client,
            ctx=user.context(project_id),
            version_id=prepared.version_id,
            sha256=prepared.sha256,
            actor_id=str(user.user_id),
            scope_change=prepared.scope_change,
            correlation_id=correlation_id,
            redelivery=prepared.redelivery,
            with_search_attributes=with_search_attributes,
        )
    return prepared.approval


async def regenerate_via_runtime(
    runtime: JoinedCommandRuntime,
    sessions: Any,
    get_client: Any,
    user: CurrentUser,
    project_id: uuid.UUID,
    hint: str | None,
    key: str | None,
    *,
    with_search_attributes: bool = True,
    answers: Any = None,
) -> Any:
    """Commit-first template for SOW regeneration. The spec's run id is generated BEFORE the commit (the
    transition `regenerate` is already keyed `{run_id}:regenerate`); ONE joined command commits transition +
    SOW_REGENERATE_STARTED audit + lease + journal; the workflow starts OUTSIDE the lock under its deterministic
    id with `conflict=FAIL`. From SOW_REVIEW nothing but the audit commits (the SowRegenerate workflow does the
    work), so a lost start there leaves nothing stuck. From SOW_GENERATION_FAILED the project moves to
    SOW_GENERATING: a rejected start is compensated back to SOW_GENERATION_FAILED, a crash in the gap is
    re-driven by `sbam_workers.mirror.start_orphan_regenerates` (bounded)."""
    import asyncio

    from sbam_contracts.state_machines import Actor
    from sbam_contracts.state_machines import ProjectPipelineState as P
    from temporalio.common import WorkflowIDConflictPolicy

    from sbam_api.core.ids import uuid7
    from sbam_api.core.logging import correlation_id_var
    from sbam_api.core.offload import session_scope
    from sbam_api.pipeline.service import PendingRun, TemporalUnavailable
    from sbam_api.projects.models import Project
    from sbam_api.sow import regenerate as rg
    from sbam_api.state_machine import TransitionCommand, apply_transition
    from sbam_api.temporal.client import OrchestratorUnavailable
    from sbam_api.temporal.service import PipelineRunning, start_run

    correlation_id = correlation_id_var.get() or str(uuid7())
    hint = rg.clean_hint(hint)
    answers = rg.clean_answers(answers)
    if key:
        async with session_scope(sessions) as look:
            replay = await asyncio.to_thread(rg._prior, look, user, project_id, key)
        if replay is not None:
            return replay
    operation = key or "op-" + uuid.uuid4().hex

    def commit(session: Session) -> tuple[Any, bool]:
        require_assigned_fde(session, user, project_id)
        with operation_correlation(operation):
            project, kv = rg._check(session, user, project_id)
            resumed = P(project.state) is P.SOW_GENERATION_FAILED
            spec = rg._spec(
                user, project, kv, hint, correlation_id, with_search_attributes, answers
            )
            rg._commit(
                session,
                user,
                project,
                PendingRun(id=spec.input.run_id, temporal_workflow_id=spec.workflow_id),
                resumed,
                hint,
                key,
                correlation_id,
                len(answers or ()),
            )
            return spec, resumed

    spec, resumed = await asyncio.to_thread(
        run_joined, runtime, user, commit,
        command="sow_regenerate", payload=[str(project_id), hint, *([[a.model_dump() for a in answers]] if answers else [])],
        key=operation,
        role=SessionRole.FDE, commit_as_flush=True,
    )  # fmt: skip
    try:
        client = await get_client()
        return await start_run(
            client, sessions, spec, with_search_attributes=with_search_attributes,
            conflict=WorkflowIDConflictPolicy.FAIL,
        )  # fmt: skip
    except PipelineRunning:
        raise rg.generating() from None
    except OrchestratorUnavailable:
        if resumed:

            def compensate(session: Session) -> None:
                with operation_correlation(operation):
                    apply_transition(
                        session, user.context(project_id),
                        TransitionCommand(
                            model=Project, entity_id=project_id, event="sow_generation_failed",
                            actor=Actor.SYSTEM, actor_id="SYSTEM", correlation_id=operation,
                            idempotency_key=f"{spec.input.run_id}:start_rejected",
                        ),
                    )  # fmt: skip

            await asyncio.to_thread(
                run_joined, runtime, user, compensate,
                command="sow_regenerate_compensate", payload=[str(project_id), str(spec.input.run_id)],
                key="op-" + uuid.uuid4().hex, role=SessionRole.FDE, commit_as_flush=True,
            )  # fmt: skip
        raise TemporalUnavailable() from None
