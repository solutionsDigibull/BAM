"""`SowClarify`: `sow-clarify-<knowledge_version_id>`, started (or joined) by
POST P/sow/clarifications.

It only runs `clarify_sow`, so the API can wait for the questions and hand them to the FDE. The
questions are not stored: they are the workflow's result, and a repeat request is cheap because the
identical model input is answered from the derivative cache. Deterministic: the model call is the
activity.
"""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from sbam_contracts.pipeline import StageRef
    from sbam_contracts.runs import TaskQueue
    from sbam_contracts.sow_api import SOW_CLARIFY
    from sbam_contracts.sow_clarify import ClarificationQuestions

    from sbam_workers.registry import workflow_for

# One question run is a single LLM call: far shorter than a SOW generation (15 min, 3 attempts).
CLARIFY_TIMEOUT = timedelta(minutes=5)
CLARIFY_RETRY = RetryPolicy(
    maximum_attempts=2,
    # the bundle is not usable: a retry reads the same bundle
    non_retryable_error_types=["KnowledgeNotReady", "HASH_MISMATCH", "SchemaInvalidAfterRetries"],
)


@workflow_for(TaskQueue.LLM)
@workflow.defn(name=SOW_CLARIFY, sandboxed=True)
class SowClarify:
    @workflow.run
    async def run(self, inp: StageRef) -> ClarificationQuestions:
        questions: ClarificationQuestions = await workflow.execute_activity(
            "clarify_sow",
            inp,
            task_queue=TaskQueue.LLM.value,
            start_to_close_timeout=CLARIFY_TIMEOUT,
            retry_policy=CLARIFY_RETRY,
            result_type=ClarificationQuestions,
        )
        return questions
