"""POST P/sow/regenerate with the FDE's clarification answers: they reach `generate_sow`'s input
(cleaned), are bounded at the contract, and are refused, never dropped, where the pipeline's resume
cannot carry them."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from test_auth import problem
from test_sow_api import Harness


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def a(n: int = 1, **change: Any) -> dict[str, Any]:
    return {
        "id": f"Q{n}",
        "question": "What margin is applied on the costed BOM?",
        "answer": "12 percent on materials",
        **change,
    }


def test_a01_answers_reach_the_generate_input_cleaned_and_are_audited_as_a_count(
    h: Harness,
) -> None:
    res = h.regenerate({"answers": [a(1, answer="  12 percent\x07 "), a(2)]})
    assert res.status_code == 202, res.text
    [call] = h.temporal.calls
    got = call["arg"].answers
    assert [(x.id, x.answer) for x in got] == [
        ("Q1", "12 percent"),
        ("Q2", "12 percent on materials"),
    ]
    [audit] = h.trail("project", "SOW_REGENERATE_STARTED")
    assert audit.after is not None
    assert audit.after["answers"] == 2
    assert "12 percent" not in str(audit.after)  # the FDE's text is not copied into the audit


def test_a02_no_answers_changes_nothing(h: Harness) -> None:
    assert h.regenerate({"hint": "x"}).status_code == 202
    [call] = h.temporal.calls
    assert call["arg"].answers is None
    [audit] = h.trail("project", "SOW_REGENERATE_STARTED")
    assert audit.after is not None
    assert "answers" not in audit.after


@pytest.mark.parametrize(
    "answers",
    [
        [a(1), a(1)],  # one answer per question
        [a(1, id="X1")],  # not a question id
        [a(1, answer="   ")],  # nothing said
        [a(1, answer="x" * 2001)],
        [a(1, question="q" * 401)],
        [a(n) for n in range(1, 14)],  # 13 > MAX_QUESTIONS
    ],
)
def test_a03_unbounded_or_malformed_answers_are_422_and_start_nothing(
    h: Harness, answers: list[dict[str, Any]]
) -> None:
    problem(h.regenerate({"answers": answers}), 422, "VALIDATION_ERROR")
    assert h.temporal.calls == []


def test_a04_an_answer_that_is_only_control_characters_is_422(h: Harness) -> None:
    problem(h.regenerate({"answers": [a(1, answer="\x07\x08")]}), 422, "VALIDATION_ERROR")
    assert h.temporal.calls == []


def test_a05_after_a_failed_generation_the_resumed_pipeline_carries_the_answers(
    h: Harness,
) -> None:
    h.set_pipeline_state("SOW_GENERATION_FAILED")
    res = h.regenerate({"hint": "Shorter", "answers": [a(1, answer="  12 percent\x07 ")]})
    assert res.status_code == 202, res.text
    assert res.json()["run"]["type"] == "ProjectPipeline"
    [call] = h.temporal.calls
    arg = call["arg"]
    assert arg.resume.stage == "sow" and arg.sow_hint == "Shorter"
    assert [(x.id, x.answer) for x in arg.sow_answers] == [("Q1", "12 percent")]  # cleaned
    [audit] = h.trail("project", "SOW_REGENERATE_STARTED")
    assert audit.after is not None
    assert audit.after["answers"] == 1 and audit.after["resumed"] is True
    assert h.project_state() == "SOW_GENERATING"
