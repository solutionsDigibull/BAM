"""The FDE's clarification answers in staged and map_reduce generation (they were refused with
ANSWERS_UNSUPPORTED before): every call that writes SOW content sees them, the calls that only
describe a document do not, and the final check counts them as a source."""

import asyncio
import dataclasses
import uuid

import pytest
from llm_db import FakeBifrost
from sbam_contracts.sow_clarify import ClarifyAnswer, answers_block
from sbam_workers.sow import generate as gen
from sbam_workers.sow.generate import generate_version
from sbam_workers.sow.staged import run_staged
from test_884_sow_map_reduce import Router as MapReduceRouter
from test_884_sow_map_reduce import deps as mr_deps
from test_sow_generate import Gen, g  # noqa: F401  (g is the fixture)
from test_sow_staged import FEATURES_HEAD, OUTLINE_HEAD, PLAN_HEAD, Router

ANSWERS = answers_block(
    [ClarifyAnswer(id="Q1", question="What margin is applied?", answer="12 percent on materials")]
)
BLOCK = '<data name="answers">'


def user(request: dict) -> str:  # type: ignore[type-arg]
    return str(request["messages"][1]["content"])


def staged(g: Gen, bifrost: FakeBifrost, answers: str | None) -> uuid.UUID:  # noqa: F811
    deps = dataclasses.replace(g.deps(bifrost), mode="staged")
    return asyncio.run(generate_version(deps, g.ref, g.scope(), answers=answers))


def test_m01_staged_plan_outline_and_every_module_call_see_the_answers(
    g: Gen,  # noqa: F811
) -> None:
    bifrost = Router()
    staged(g, bifrost, ANSWERS)
    [v] = g.versions()
    assert v.state == "GENERATED"
    for head, n in ((PLAN_HEAD, 1), (OUTLINE_HEAD, 1), (FEATURES_HEAD, 2)):
        asked = bifrost.asked(head)
        assert len(asked) == n
        assert all(BLOCK in user(r) and "12 percent on materials" in user(r) for r in asked), head


def test_m02_staged_without_answers_has_no_answers_block_anywhere(g: Gen) -> None:  # noqa: F811
    bifrost = Router()
    staged(g, bifrost, None)
    assert bifrost.requests and all(BLOCK not in user(r) for r in bifrost.requests)


def test_m03_the_staged_final_check_counts_the_answers_as_a_source(g: Gen) -> None:  # noqa: F811
    bifrost = Router()
    deps = g.deps(bifrost)
    bundle = gen._bundle(deps, g.ref)
    _result, full, _verification = asyncio.run(
        run_staged(
            deps.llm,
            bundle,
            deps.embed,
            g.scope(),
            budget_tokens=deps.budget_tokens,
            check_document=gen.check_document,
            citation_errors=gen.citation_errors,
            hint=None,
            fresh=False,
            answers=ANSWERS,
        )
    )
    assert full.blocks["answers"] == ANSWERS  # the merged SOW is grounded against this context


def test_m04_map_reduce_only_the_reduce_step_sees_the_answers(g: Gen) -> None:  # noqa: F811
    bifrost = MapReduceRouter()
    deps = mr_deps(g, bifrost)
    asyncio.run(generate_version(deps, g.ref, g.scope(), answers=ANSWERS))
    assert bifrost.digests and all(BLOCK not in user(r) for r in bifrost.digests)
    [reduce] = bifrost.reduces
    assert BLOCK in user(reduce) and "12 percent on materials" in user(reduce)


def test_m05_map_reduce_without_answers_has_no_answers_block(g: Gen) -> None:  # noqa: F811
    bifrost = MapReduceRouter()
    asyncio.run(generate_version(mr_deps(g, bifrost), g.ref, g.scope()))
    assert all(BLOCK not in user(r) for r in bifrost.requests)


@pytest.mark.parametrize("name", ["sow-outline", "sow-module-features", "sow-reduce"])
def test_m06_the_prompts_that_get_the_block_describe_it(name: str) -> None:
    """The prompt versions that explain the `answers` block exist and the old ones stay released."""
    from sbam_workers.llm.registry import PROMPTS_DIR

    new = (PROMPTS_DIR / name / "v1.1.0.md").read_text(encoding="utf-8")
    old = (PROMPTS_DIR / name / "v1.0.0.md").read_text(encoding="utf-8")
    assert "`answers`" in new and "`answers`" not in old
