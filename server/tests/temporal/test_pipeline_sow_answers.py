"""The resumed regenerate carries the FDE's clarification answers into `generate_sow`
(PipelineInput.sow_answers -> SowGenerateInput.answers), on Temporal's time-skipping server.

A start without answers (every history recorded before the field existed) hands the activity the
same input as before: `answers` is None."""

import uuid

from pipeline_db import new_project
from sbam_contracts.pipeline import (
    Cancel,
    IdResult,
    PipelineStage,
    ResumeState,
    SowGenerateInput,
)
from sbam_contracts.sow_clarify import ClarifyAnswer
from sbam_workers.stub_ids import stub_id
from sqlalchemy.orm import Session, sessionmaker
from temporalio import activity
from test_project_pipeline import FDE, TENANT, environment, finish, run, start, until

ANSWERS = [
    ClarifyAnswer(id="Q1", question="What margin is applied?", answer="12 percent on materials"),
    ClarifyAnswer(id="Q2", question="Who approves a quote?", answer="Not decided yet"),
]


def recorder(seen: list[SowGenerateInput]):  # type: ignore[no-untyped-def]
    @activity.defn(name="generate_sow")
    async def generate_sow(inp: SowGenerateInput) -> IdResult:
        seen.append(inp)
        return IdResult(id=stub_id(inp, "sow"))

    return generate_sow


def resumed(sessions: sessionmaker[Session]) -> tuple[uuid.UUID, ResumeState]:
    project = new_project(sessions, TENANT, state="SOW_GENERATING")
    okf = uuid.uuid4()
    return project, ResumeState(stage=PipelineStage.SOW, refs={"knowledge": okf, "okf": okf})


def test_sa01_a_resumed_regenerate_hands_its_answers_to_generate_sow() -> None:
    seen: list[SowGenerateInput] = []

    async def scenario(sessions: sessionmaker[Session]) -> None:
        project, resume = resumed(sessions)
        async with environment({"generate_sow": recorder(seen)}) as env:
            handle = await start(
                env, sessions, project, resume=resume, sow_hint="Shorter", sow_answers=ANSWERS
            )
            await until(handle, PipelineStage.WAIT_SOW_APPROVAL)
            await handle.signal("cancel", Cancel(reason="test done", actor_id=FDE))
            await finish(handle)

    run(scenario)
    [inp] = seen
    assert inp.answers == ANSWERS and inp.hint == "Shorter"


def test_sa02_without_answers_generate_sow_gets_none_as_before() -> None:
    seen: list[SowGenerateInput] = []

    async def scenario(sessions: sessionmaker[Session]) -> None:
        project, resume = resumed(sessions)
        async with environment({"generate_sow": recorder(seen)}) as env:
            handle = await start(env, sessions, project, resume=resume, sow_hint="Shorter")
            await until(handle, PipelineStage.WAIT_SOW_APPROVAL)
            await handle.signal("cancel", Cancel(reason="test done", actor_id=FDE))
            await finish(handle)

    run(scenario)
    [inp] = seen
    assert inp.answers is None and inp.hint == "Shorter"
