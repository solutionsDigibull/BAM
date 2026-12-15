"""#914 (WG-33) the mock upstream answers an unseen `sbam-corrector`, `sbam-reviewer` and
`sbam-relevance` prompt itself, from the data in it. Each answer goes through the real stage code,
and no model is called."""

import asyncio
import json
from typing import Any

import pytest
from llm_db import make_client, scope
from sbam_contracts.documents import RELEVANCE_BANDS, RelevanceAnswer, RelevanceLevel
from sbam_contracts.knowledge import KnowledgeVerifyAnswer
from sbam_contracts.repo_catalog import CatalogCandidate, RepoScoutAnswer
from sbam_contracts.repo_decision import RepoSource
from sbam_contracts.review import ReviewAnswer, ReviewVerdict
from sbam_workers.build.codegen import load_template, render_skeleton
from sbam_workers.build.codegen.bodies import CodeBodies
from sbam_workers.build.codegen.correction import correct_code
from sbam_workers.build.codegen.params import GATES_PARAM
from sbam_workers.build.wiring import gates_text
from sbam_workers.llm.client import compose
from sbam_workers.llm.registry import PromptRegistry
from test_llm_mock_codegen import (
    BIFROST_DIR,
    FIXTURES,
    MockBifrost,
    feature,
    params_of,
    raw_skills,
    srv,
)
from test_llm_mock_codegen import generate as generate_code


@pytest.fixture
def mock() -> Any:
    return srv.build(FIXTURES, BIFROST_DIR / "aliases.json")


def ask(mock: Any, alias: str, prompt_id: str, output: Any, context: dict[str, str]) -> Any:
    """What `LlmClient.run` sends for a prompt, answered by the mock; the parsed answer."""
    messages, _ = compose(PromptRegistry().get(prompt_id), output, context)
    body = {
        "model": f"{alias}-primary",
        "messages": messages,
        "metadata": {"prompt_id": prompt_id},
    }
    status, reply = mock.chat(body)
    assert status == 200, reply
    return output.model_validate_json(reply["choices"][0]["message"]["content"])


def test_wg33_t40_the_three_aliases_are_marked() -> None:
    specs = json.loads((BIFROST_DIR / "aliases.json").read_text())
    marked = {a: s["mock"] for a, s in specs.items() if s.get("mock") in srv.DERIVED}
    assert marked == {
        "sbam-isatvon": "isatvon",
        "sbam-codegen": "codegen",
        "sbam-testgen": "testgen",
        "sbam-corrector": "corrector",
        "sbam-reviewer": "reviewer",
        "sbam-relevance": "relevance",
        "sbam-repo-scout": "repo-scout",
        "sbam-verify": "verify",  # #1487
    }


def test_wg33_t41_the_correction_is_valid_bodies_that_pass_the_precheck() -> None:
    """A Sub-Skill whose bodies a gate refused gets bodies that pass again, and no ISATVON patch."""
    raw = raw_skills(feature(1))[0]
    template, params, skeleton, built = generate_code(raw)
    broken = CodeBodies(
        action_body="while True:\n    pass\n",
        check_body="return {}\n",
        state_queries={},
        helpers="",
    )
    client, _ = make_client(MockBifrost())
    found = [{"gate": "AST_LOOPS", "code": "MANUAL_LOOP", "message": "while loop"}]
    out = asyncio.run(
        correct_code(
            client,
            scope(),
            sub_skill=raw,
            current=broken,
            template=template,
            params={**params, GATES_PARAM: gates_text(raw)},
            skeleton=skeleton,
            modules=["fastmcp"],
            findings=found,
        )
    )
    assert out.findings == (), out.findings
    assert out.output.isatvon_patch is None and out.output.bodies is not None
    # the same bodies the codegen mode writes; the real request sorts the Sub-Skill's keys, so the
    # fields of the returned dict (and only they) may come in another order
    again, first = out.bodies.model_dump(), built.bodies.model_dump()
    assert {k: v for k, v in again.items() if k != "action_body"} == {
        k: v for k, v in first.items() if k != "action_body"
    }
    assert sorted(again["action_body"].splitlines()) == sorted(first["action_body"].splitlines())
    assert render_skeleton(load_template("fastmcp-loopy", "1.0.1"), params_of(raw))  # still renders


def test_wg33_t42_the_review_passes_with_no_finding(mock: Any) -> None:
    spec = json.dumps({"a_automation": {"action_step": "Price every line"}})
    answer = ask(mock, "sbam-reviewer", "review-diff", ReviewAnswer, {"spec": spec, "diff": "+x"})
    assert answer.verdict is ReviewVerdict.PASS and answer.findings == []


@pytest.mark.parametrize(
    ("document", "level"),
    [
        ("Quote price list: every product, unit price and the discount rules for quotes.", "HIGH"),
        ("Quote requests notes: price questions come by email.", "MEDIUM"),
        ("Holiday photos from the company picnic, nothing else.", "LOW"),
        ("   ", "LOW"),
    ],
)
def test_wg33_t43_relevance_follows_the_goals_words_inside_its_band(
    mock: Any, document: str, level: str
) -> None:
    goal = "Answer quote requests with the product price and discount rules"
    context = {"goal": goal, "title": "file.md", "document": document}
    answer = ask(mock, "sbam-relevance", "score-relevance", RelevanceAnswer, context)
    assert answer.level is RelevanceLevel(level)
    low, high = RELEVANCE_BANDS[answer.level]
    assert low <= answer.score <= high
    again = ask(mock, "sbam-relevance", "score-relevance", RelevanceAnswer, context)
    assert again == answer  # deterministic


def test_1487_verify_mock_writes_five_grounded_pairs(mock: Any) -> None:
    """#1487: the mock answers `verify-knowledge` with up to five pairs from the material sent."""
    # six blocks: only five pairs come back
    entities = "\n".join(f"Machine: Press {n}\n  -[RUNS]-> Line {n}" for n in range(1, 7))
    context = {"goal": "", "entities": entities, "passages": "Shift A starts at 6."}
    answer = ask(mock, "sbam-verify", "verify-knowledge", KnowledgeVerifyAnswer, context)
    assert len(answer.pairs) == 5
    assert answer.pairs[0].question == "What is Press 1?"
    assert "Press 1 -[RUNS]-> Line 1" in answer.pairs[0].answer
    assert ask(mock, "sbam-verify", "verify-knowledge", KnowledgeVerifyAnswer, context) == answer


def test_1487_verify_mock_falls_back_to_passages(mock: Any) -> None:
    context = {"goal": "", "entities": "", "passages": "Shift A starts at 6.\n---\nShift B at 14."}
    answer = ask(mock, "sbam-verify", "verify-knowledge", KnowledgeVerifyAnswer, context)
    assert [p.answer for p in answer.pairs] == ["Shift A starts at 6.", "Shift B at 14."]


def test_wg33_t44_no_data_or_a_prompt_off_the_default_path_still_needs_a_fixture(
    mock: Any,
) -> None:
    def chat(model: str, prompt_id: str, **blocks: str) -> tuple[int, dict[str, Any]]:
        user = "\n\n".join(f'<data name="{k}">\n{v}\n</data>' for k, v in blocks.items())
        messages = [{"role": "system", "content": "x"}, {"role": "user", "content": user or "-"}]
        body = {"model": f"{model}-primary", "messages": messages}
        status, reply = mock.chat({**body, "metadata": {"prompt_id": prompt_id}})
        return status, reply

    cases = [
        ("sbam-corrector", "correct-code", {}),
        ("sbam-corrector", "correct-code", {"isatvon": "{}"}),
        ("sbam-reviewer", "review-diff", {"diff": "+x"}),
        ("sbam-relevance", "score-relevance", {"goal": "g"}),
        ("sbam-corrector", "change-note", {"spec": "{}"}),  # the FDE's note classifier
        ("sbam-repo-scout", "repo-scout", {"goal": "g", "document": "d"}),  # no candidates
    ]
    for model, prompt_id, blocks in cases:
        status, reply = chat(model, prompt_id, **blocks)
        assert status == 422 and reply["error"]["code"] == "MOCK_FIXTURE_MISSING", (model, blocks)


def test_wg33_t45_the_repo_scout_scores_every_candidate_by_its_words(mock: Any) -> None:
    """The choose-a-repo step of every build asks `sbam-repo-scout`; the mock must answer it."""
    entries = [
        CatalogCandidate(
            id=f"c-{name}",
            url=f"https://github.com/acme/{name}",
            notes=notes,
            source=RepoSource.ADMIN_AGENTS,
            master_entry_id="m-1",
            stable_id=f"s-{name}",
            agent_name=name,
        )
        for name, notes in [("rfq-intake", "quote request intake"), ("payroll", "salary run")]
    ]
    shown = [
        {"id": c.id, "url": c.url, "notes": c.notes, "agent_name": c.agent_name} for c in entries
    ]
    context = {
        "goal": "Answer every quote request intake",
        "sub_skill": json.dumps({"name": "Quote request intake"}),
        "candidates": json.dumps(shown),
    }
    answer = ask(mock, "sbam-repo-scout", "repo-scout", RepoScoutAnswer, context)
    scores = {s.candidate_id: s.score for s in answer.scores}
    assert set(scores) == {c.id for c in entries}  # one score each, only known ids
    assert scores["c-rfq-intake"] > scores["c-payroll"]
    assert all(0.0 <= v <= 1.0 for v in scores.values())
    assert ask(mock, "sbam-repo-scout", "repo-scout", RepoScoutAnswer, context) == answer
