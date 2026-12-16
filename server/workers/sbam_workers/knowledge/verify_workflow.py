"""`KnowledgeVerify` (#1487): `knowledge-verify-<project_id>`, from POST P/knowledge/{kv}/verify.

Runs `verify_knowledge` (the LLM writes the Verify pairs and stores them on the version) and
mirrors the run's state. When the activity fails for good (transport, timeouts), the failure is
recorded on the version so the screen can say so. It never changes the version's state.
Deterministic: everything with side effects is an activity.
"""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from sbam_contracts.knowledge import KNOWLEDGE_VERIFY
    from sbam_contracts.pipeline import StageRef
    from sbam_contracts.runs import MirrorUpdate, RunState, TaskQueue

    from sbam_workers.mirror import update_run_mirror
    from sbam_workers.registry import workflow_for

QUICK_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    maximum_interval=timedelta(seconds=10),
    maximum_attempts=6,
)
# One short LLM call: 5 minutes start-to-close, 3 attempts.
VERIFY_RETRY = RetryPolicy(maximum_attempts=3, initial_interval=timedelta(seconds=5))


@workflow_for(TaskQueue.LLM)
@workflow.defn(name=KNOWLEDGE_VERIFY, sandboxed=True)
class KnowledgeVerify:
    @workflow.run
    async def run(self, inp: StageRef) -> str:
        self.inp = inp
        await self._mirror(RunState.RUNNING, "verify", None)
        try:
            state: str = await workflow.execute_activity(
                "verify_knowledge",
                inp,
                task_queue=TaskQueue.LLM.value,
                start_to_close_timeout=timedelta(minutes=5),
                retry_policy=VERIFY_RETRY,
                result_type=str,
            )
        except ActivityError as exc:
            error = getattr(exc.cause, "type", None) or type(exc.cause).__name__
            try:
                await workflow.execute_activity(
                    "record_verify_failure",
                    inp,
                    task_queue=TaskQueue.LLM.value,
                    start_to_close_timeout=timedelta(seconds=30),
                    retry_policy=QUICK_RETRY,
                )
            except ActivityError:
                workflow.logger.warning("verify failure not recorded on the version")
            await self._mirror(RunState.FAILED, "verify", f"verify_knowledge: {error}")
            raise
        await self._mirror(RunState.COMPLETED, "done", None)
        return state

    async def _mirror(self, state: RunState, stage: str, error: str | None) -> None:
        info = workflow.info()
        update = MirrorUpdate(
            tenant_id=self.inp.tenant_id,
            project_id=self.inp.project_id,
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
        except ActivityError:
            workflow.logger.warning("run mirror update failed; the reconciler will repair it")
