"""#1487: `KnowledgeVerify` runs `verify_knowledge` and mirrors the run; when the activity fails for
good, the failure is recorded on the version (`record_verify_failure`) and the run fails."""

import asyncio
import uuid
from dataclasses import dataclass, field

import pytest
from sbam_api.core.ids import uuid7
from sbam_contracts.pipeline import StageRef
from sbam_contracts.runs import MirrorUpdate, RunState, TaskQueue
from sbam_workers.knowledge.verify_workflow import KnowledgeVerify
from temporalio import activity
from temporalio.client import WorkflowFailureError
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.exceptions import ApplicationError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

QUEUE = TaskQueue.LLM.value


@dataclass
class Fakes:
    fail: bool = False
    calls: int = 0
    failures: list[uuid.UUID] = field(default_factory=list)
    mirrored: list[RunState] = field(default_factory=list)


def run(fakes: Fakes) -> str:
    @activity.defn(name="verify_knowledge")
    async def verify_knowledge(inp: StageRef) -> str:
        fakes.calls += 1
        if fakes.fail:
            raise ApplicationError("Bifrost is down", type="ConnectionError")
        return "READY"

    @activity.defn(name="record_verify_failure")
    async def record_verify_failure(inp: StageRef) -> None:
        fakes.failures.append(inp.ref_id)

    @activity.defn(name="update_run_mirror")
    async def update_run_mirror(update: MirrorUpdate) -> None:
        fakes.mirrored.append(update.state)

    inp = StageRef(
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        run_id=uuid7(),
        correlation_id="t1487",
        ref_id=uuid7(),
    )

    async def scenario() -> str:
        env = await WorkflowEnvironment.start_time_skipping(data_converter=pydantic_data_converter)
        async with env:
            async with Worker(
                env.client,
                task_queue=QUEUE,
                workflows=[KnowledgeVerify],
                activities=[verify_knowledge, record_verify_failure, update_run_mirror],
            ):
                return await env.client.execute_workflow(
                    KnowledgeVerify.run,
                    inp,
                    id=f"knowledge-verify-{inp.project_id}",
                    task_queue=QUEUE,
                )

    return asyncio.run(scenario())


def test_1487_t20_a_run_writes_the_pairs_and_completes() -> None:
    fakes = Fakes()
    assert run(fakes) == "READY"
    assert fakes.calls == 1 and fakes.failures == []
    assert fakes.mirrored == [RunState.RUNNING, RunState.COMPLETED]


def test_1487_t21_a_failure_is_recorded_on_the_version_and_the_run_fails() -> None:
    fakes = Fakes(fail=True)
    with pytest.raises(WorkflowFailureError):
        run(fakes)
    assert fakes.calls == 3  # retried, then given up
    assert len(fakes.failures) == 1
    assert fakes.mirrored == [RunState.RUNNING, RunState.FAILED]
