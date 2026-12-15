"""`clarify_sow` and the `answers` of `generate_sow`'s input: the activity-level wiring.

The logic itself (questions, answers block, grounding) is in test_sow_clarify.py; here the
activities are run the way Temporal runs them, so the input model and the scope are exercised."""

import asyncio
import json
import uuid
from typing import Any

import pytest
from llm_db import FakeBifrost, completion
from sbam_contracts.pipeline import SowGenerateInput, StageRef
from sbam_contracts.sow_clarify import ClarificationQuestions, ClarifyAnswer, answers_block
from sbam_workers.registry import collect
from sbam_workers.sow import clarify, generate
from temporalio.testing import ActivityEnvironment
from test_sow_clarify import question
from test_sow_generate import Gen, g  # noqa: F401  (g is the fixture)

RUN = uuid.UUID("00000000-0000-7000-8000-000000000001")


def _inp(cls: type, g: Gen, **extra: Any) -> Any:  # noqa: F811
    return cls(
        tenant_id=g.ref.tenant_id,
        project_id=g.ref.project_id,
        correlation_id="c",
        run_id=RUN,
        ref_id=g.ref.ref_id,
        **extra,
    )


def test_c01_clarify_sow_runs_as_an_activity_and_returns_the_questions(
    g: Gen, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    bifrost = FakeBifrost([completion(json.dumps({"questions": [question(1)]}))])
    monkeypatch.setattr(clarify, "_deps", lambda: g.deps(bifrost))
    out = asyncio.run(ActivityEnvironment().run(clarify.clarify_sow, _inp(StageRef, g)))
    assert isinstance(out, ClarificationQuestions)
    assert [q.id for q in out.questions] == ["Q1"]


def test_c02_clarify_sow_is_registered_on_the_llm_queue() -> None:
    from sbam_contracts.runs import TaskQueue
    from temporalio import activity

    _, acts = collect(TaskQueue.LLM)
    names = {activity._Definition.must_from_callable(a).name for a in acts}
    assert {"clarify_sow", "generate_sow"} <= names


def test_c03_generate_sow_passes_the_answers_as_the_data_block(
    g: Gen, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    seen: dict[str, Any] = {}

    async def fake(deps: Any, ref: StageRef, scope: Any, **kw: Any) -> uuid.UUID:
        seen.update(kw, ref=ref)
        return uuid.UUID(int=7)

    answers = [ClarifyAnswer(id="Q1", question="What margin is applied?", answer="12 percent")]
    monkeypatch.setattr(generate, "_deps", lambda: g.deps(FakeBifrost([])))
    monkeypatch.setattr(generate, "generate_version", fake)
    inp = _inp(SowGenerateInput, g, hint="h", fresh=True, answers=answers)
    out = asyncio.run(ActivityEnvironment().run(generate.generate_sow, inp))
    assert out.id == uuid.UUID(int=7)
    assert seen["answers"] == answers_block(answers)
    assert (seen["hint"], seen["fresh"]) == ("h", True)
    assert type(seen["ref"]) is StageRef  # the extra fields are not carried into the stage ref


def test_c04_no_answers_means_no_answers_block(
    g: Gen, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    seen: dict[str, Any] = {}

    async def fake(deps: Any, ref: StageRef, scope: Any, **kw: Any) -> uuid.UUID:
        seen.update(kw)
        return uuid.UUID(int=7)

    monkeypatch.setattr(generate, "_deps", lambda: g.deps(FakeBifrost([])))
    monkeypatch.setattr(generate, "generate_version", fake)
    asyncio.run(ActivityEnvironment().run(generate.generate_sow, _inp(SowGenerateInput, g)))
    assert seen["answers"] is None


def test_c05_the_contract_caps_the_answers_at_one_per_possible_question() -> None:
    from pydantic import ValidationError
    from sbam_contracts.sow_clarify import MAX_QUESTIONS

    one = ClarifyAnswer(id="Q1", question="What margin is applied?", answer="x")

    def build(n: int) -> SowGenerateInput:
        return SowGenerateInput(
            tenant_id=uuid.uuid4(),
            project_id=uuid.uuid4(),
            correlation_id="c",
            run_id=RUN,
            ref_id=uuid.uuid4(),
            answers=[one] * n,
        )

    build(MAX_QUESTIONS)
    with pytest.raises(ValidationError):
        build(MAX_QUESTIONS + 1)
