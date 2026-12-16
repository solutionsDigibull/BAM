"""`SowRegenerate` (E6.3): `sow-<project_id>`, started by POST P/sow/regenerate while the SOW is in
review.

`generate_sow` with the FDE's hint and the pipeline stage's timeouts and retries. It never moves the
project's pipeline state: ProjectPipeline is still waiting for the approval, and the new version
becomes the current one (or, if generation fails, a GENERATION_FAILED version is recorded and the
current one stays). The FDE gets a notification either way. Deterministic: everything with side
effects is an activity.
"""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from sbam_contracts.pipeline import IdResult, SowGenerateInput
    from sbam_contracts.runs import RunState, TaskQueue
    from sbam_contracts.sow_api import SOW_REGENERATE

    from sbam_workers.registry import workflow_for
    from sbam_workers.run_status import mirror_run, notify_run
    from sbam_workers.sow.generate import GENERATE_SOW_ATTEMPTS

# TD §13.3: the LLM stages, 15 min start-to-close, 3 attempts (as ProjectPipeline's PLAN).
GENERATE_RETRY = RetryPolicy(maximum_attempts=GENERATE_SOW_ATTEMPTS)


@workflow_for(TaskQueue.LLM)
@workflow.defn(name=SOW_REGENERATE, sandboxed=True)
class SowRegenerate:
    @workflow.run
    async def run(self, inp: SowGenerateInput) -> IdResult:
        self.inp = inp
        await self._mirror(RunState.RUNNING, "sow", None)
        try:
            version: IdResult = await workflow.execute_activity(
                "generate_sow",
                inp,
                task_queue=TaskQueue.LLM.value,
                start_to_close_timeout=timedelta(minutes=15),
                retry_policy=GENERATE_RETRY,
                result_type=IdResult,
            )
        except ActivityError as exc:
            error = getattr(exc.cause, "type", None) or type(exc.cause).__name__
            await self._notify(
                "sow.regeneration_failed", {"error": error, "next_action": "regenerate"}
            )
            await self._mirror(RunState.FAILED, "sow", f"generate_sow: {error}")
            raise
        await self._notify("sow.regenerated", {"sow_version_id": str(version.id)})
        await self._mirror(RunState.COMPLETED, "done", None)
        return version

    async def _notify(self, kind: str, payload: dict[str, str]) -> None:
        await notify_run(
            self.inp.tenant_id,
            self.inp.project_id,
            self.inp.correlation_id,
            kind,
            payload,
            entity_type="project",
            entity_id=self.inp.project_id,
            run_id=self.inp.run_id,
        )

    async def _mirror(self, state: RunState, stage: str, error: str | None) -> None:
        await mirror_run(
            self.inp.tenant_id, self.inp.project_id, state, stage, error, catch=(ActivityError,)
        )
