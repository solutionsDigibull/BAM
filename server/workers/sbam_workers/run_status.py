"""Shared workflow-side run-status helpers (mirror + notify).

`RequestChangeApply`, `KnowledgeRebuild`, `WorkflowCommit`, `MastersScanImport`, `SowRegenerate` and
`IsatvonRegenerate` are each their own small workflow (not a `ProjectPipeline`/`SubSkillBuild`
stage) and each used to carry its own copy of the same two activity calls: mirror the run row
(`update_run_mirror`) and send an in-app notification (`notify`). This module is the one copy,
imported through `workflow.unsafe.imports_passed_through()` exactly like `update_run_mirror`/
`notify` already were.

Moves no activity, changes no activity name, argument or order: a drop-in replacement for each
workflow's own `_mirror`/`_notify` method body. `ProjectPipeline`/`SubSkillBuild` report their own
run state inline through other means and are not touched here.
"""

from datetime import timedelta
from uuid import UUID

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from sbam_contracts.pipeline import NotifyRequest
    from sbam_contracts.runs import MirrorUpdate, RunState

    from sbam_workers.mirror import update_run_mirror
    from sbam_workers.pipeline_state import notify

QUICK_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    maximum_interval=timedelta(seconds=10),
    maximum_attempts=6,
)


async def mirror_run(
    tenant_id: UUID,
    project_id: UUID,
    state: RunState,
    stage: str,
    error: str | None,
    *,
    catch: tuple[type[BaseException], ...],
) -> None:
    """Update the run mirror row. `catch` is each workflow's own tolerated activity-error types
    (they differ slightly today; kept explicit here rather than widened to match silently)."""
    info = workflow.info()
    update = MirrorUpdate(
        tenant_id=tenant_id,
        project_id=project_id,
        temporal_workflow_id=info.workflow_id,
        temporal_run_id=info.first_execution_run_id,
        state=state,
        current_stage=stage,
        last_error=error,
    )
    try:
        await workflow.execute_activity(
            update_run_mirror,
            update,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=QUICK_RETRY,
        )
    except catch:
        workflow.logger.warning("run mirror update failed; the reconciler will repair it")


async def notify_run(
    tenant_id: UUID,
    project_id: UUID,
    correlation_id: str,
    kind: str,
    payload: dict[str, str],
    *,
    entity_type: str,
    entity_id: UUID,
    run_id: UUID | None = None,
) -> None:
    await workflow.execute_activity(
        notify,
        NotifyRequest(
            tenant_id=tenant_id,
            project_id=project_id,
            type=kind,
            entity_type=entity_type,
            entity_id=entity_id,
            payload=payload,
            correlation_id=correlation_id,
            idempotency_key=f"{workflow.info().first_execution_run_id}:{kind}",
            run_id=run_id,
        ),
        start_to_close_timeout=timedelta(seconds=30),
        retry_policy=QUICK_RETRY,
    )


__all__ = ["QUICK_RETRY", "mirror_run", "notify_run"]
