"""Pre-SOW clarification: the clarify worker, the `answers` block, and its grounding."""

import asyncio
import dataclasses
import json
import uuid

import pytest
from llm_db import FakeBifrost, completion
from pydantic import ValidationError
from sbam_contracts.sow_clarify import (
    MAX_QUESTIONS,
    ClarificationQuestions,
    ClarifyAnswer,
    answers_block,
)
from sbam_workers.sow import grounding
from sbam_workers.sow.clarify import ask_clarifications
from sbam_workers.sow.generate import generate_version
from temporalio.exceptions import ApplicationError
from test_sow_generate import Gen, g  # noqa: F401  (g is the fixture)


def question(n: int, **change: object) -> dict[str, object]:
    q: dict[str, object] = {
        "id": f"Q{n}",
        "question": "What margin is applied on the costed BOM?",
        "why": "The quote feature needs the margin",
        "section": "features",
        "blocking": True,
    }
    return {**q, **change}


def test_clarify_returns_the_questions_for_the_fde(g: Gen) -> None:  # noqa: F811
    bifrost = FakeBifrost([completion(json.dumps({"questions": [question(1), question(2)]}))])
    out = asyncio.run(ask_clarifications(g.deps(bifrost), g.ref, g.scope()))
    assert [q.id for q in out.questions] == ["Q1", "Q2"]
    user = bifrost.requests[0]["messages"][1]["content"]
    assert '<data name="chunks">' in user


def test_clarify_with_nothing_missing_is_an_empty_list(g: Gen) -> None:  # noqa: F811
    bifrost = FakeBifrost([completion(json.dumps({"questions": []}))])
    out = asyncio.run(ask_clarifications(g.deps(bifrost), g.ref, g.scope()))
    assert out.questions == []


def test_clarify_two_argument_embed_for_gets_tenant_and_project(g: Gen) -> None:  # noqa: F811
    seen: list[tuple[uuid.UUID, uuid.UUID]] = []

    async def embed(texts: list[str]) -> list[list[float]]:
        return [[1.0] + [0.0] * 63 for _ in texts]

    def embed_for(tenant_id: uuid.UUID, project_id: uuid.UUID):  # type: ignore[no-untyped-def]
        seen.append((tenant_id, project_id))
        return embed

    bifrost = FakeBifrost([completion(json.dumps({"questions": []}))])
    deps = dataclasses.replace(g.deps(bifrost), embed_for=embed_for)
    asyncio.run(ask_clarifications(deps, g.ref, g.scope()))
    assert seen == [(g.inp.tenant_id, g.inp.project_id)]


def test_contract_rejects_bad_questions() -> None:
    with pytest.raises(ValidationError):
        ClarificationQuestions.model_validate({"questions": [question(1, id="X1")]})
    with pytest.raises(ValidationError):
        ClarificationQuestions.model_validate({"questions": [question(1, section="nope")]})
    with pytest.raises(ValidationError):
        ClarificationQuestions.model_validate(
            {"questions": [question(n) for n in range(1, MAX_QUESTIONS + 2)]}
        )


def test_answers_block_is_one_pair_per_question() -> None:
    block = answers_block(
        [
            ClarifyAnswer(id="Q1", question="Margin?", answer="12 percent"),
            ClarifyAnswer(id="Q2", question="Sign-off?", answer="Not decided yet"),
        ]
    )
    assert block == "Q1: Margin?\nFDE: 12 percent\nQ2: Sign-off?\nFDE: Not decided yet"


def test_generate_sends_answers_as_a_data_block_and_without_them_none(g: Gen) -> None:  # noqa: F811
    with_answers = FakeBifrost([completion(g.answer())])
    asyncio.run(generate_version(g.deps(with_answers), g.ref, g.scope(), answers="Q1: x?\nFDE: 7"))
    assert '<data name="answers">\nQ1: x?\nFDE: 7\n</data>' in (
        with_answers.requests[0]["messages"][1]["content"]
    )


def test_generate_without_answers_has_no_answers_block(g: Gen) -> None:  # noqa: F811
    plain = FakeBifrost([completion(g.answer())])
    g.run(plain)
    assert 'name="answers"' not in plain.requests[0]["messages"][1]["content"]


def test_an_answer_is_a_grounding_source_for_numbers_and_roles() -> None:
    blocks = {
        "chunks": "The plant makes brackets.",
        "answers": "Q1: Margin?\nFDE: 12 percent, " "signed off by the Plant Director",
    }
    assert grounding.number_errors([("f.0", "margin 12%")], grounding.source_text(blocks)) == []
    assert grounding.role_errors([("roles.0", "Plant Director")], blocks) == []
    bare = {"chunks": "The plant makes brackets."}
    assert grounding.role_errors([("roles.0", "Plant Director")], bare)


@pytest.mark.parametrize("mode", ["staged", "map_reduce"])
def test_answers_are_refused_loudly_outside_single_mode(g: Gen, mode: str) -> None:  # noqa: F811
    bifrost = FakeBifrost([])
    deps = dataclasses.replace(g.deps(bifrost), mode=mode)  # type: ignore[arg-type]
    with pytest.raises(ApplicationError) as err:
        asyncio.run(generate_version(deps, g.ref, g.scope(), answers="Q1: x?\nFDE: 7"))
    assert err.value.type == "ANSWERS_UNSUPPORTED" and err.value.non_retryable
    assert bifrost.requests == []  # refused before any model call
