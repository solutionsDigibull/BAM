"""Agent package mode: a failed build is diagnosed as a code, test or spec problem.

A SPEC cause with a usable patch becomes a held ISATVON patch for the FDE (the existing card);
any other cause becomes one more finding for the agent's correction.
"""

import asyncio
import json
from collections.abc import Mapping, Sequence
from types import SimpleNamespace
from typing import Any

from fixtures import fixture_path
from sbam_contracts.build import IsatvonPatchClass
from sbam_contracts.isatvon14 import DEFAULT_LIBRARY_REGISTRY
from sbam_workers.build.diagnose import (
    Cause,
    Diagnoser,
    Diagnosis,
    Outcome,
    proposal_of,
    request_context,
)
from sbam_workers.build.review import PACKAGE_MODE_NOTE
from sbam_workers.llm.budget import BudgetExceeded
from sbam_workers.llm.client import LlmTransportError
from sbam_workers.llm.registry import PromptRegistry
from sbam_workers.llm.store import LlmScope

GATE = "/isatvon_definition/v_variables/success_gate"


def _diagnosis(**fields: Any) -> Diagnosis:
    return Diagnosis.model_validate_json(json.dumps(fields))


def _spec(patch: list[dict[str, Any]] | None) -> Diagnosis:
    return _diagnosis(
        cause="SPEC",
        rationale="the success gate hides the escalation",
        question="Which?",
        isatvon_patch=patch,
    )


def _definition() -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(
        fixture_path("isa14", "ms01_1_structured.json").read_text(encoding="utf-8")
    )
    return raw


def _gate_patch(value: str) -> list[dict[str, Any]]:
    return [{"op": "replace", "path": GATE, "value": value}]


def test_pkg_dx_t01_a_usable_spec_patch_becomes_a_behaviour_proposal() -> None:
    sub = _definition()
    old = sub["isatvon_definition"]["v_variables"]["success_gate"]
    proposal = proposal_of(_spec(_gate_patch(old)), sub, DEFAULT_LIBRARY_REGISTRY)
    assert proposal is not None
    assert proposal.patch_class is IsatvonPatchClass.BEHAVIOUR
    assert proposal.changed_paths == (GATE,)
    assert proposal.loop_spec


def test_pkg_dx_t02_an_unusable_patch_is_dropped() -> None:
    bad = [{"op": "replace", "path": "/isatvon_definition/v_variables/nope", "value": "x"}]
    assert proposal_of(_spec(bad), _definition(), DEFAULT_LIBRARY_REGISTRY) is None
    outside = [{"op": "replace", "path": "/skill_metadata/name", "value": "x"}]
    assert proposal_of(_spec(outside), _definition(), DEFAULT_LIBRARY_REGISTRY) is None


def test_pkg_dx_t03_only_a_spec_cause_is_held() -> None:
    code = _diagnosis(cause="CODE", rationale="drop the extra rules")
    sub = _definition()
    assert proposal_of(code, sub, DEFAULT_LIBRARY_REGISTRY) is None
    assert proposal_of(_spec(None), sub, DEFAULT_LIBRARY_REGISTRY) is None


def test_pkg_dx_t04_code_and_test_causes_become_a_finding_for_the_agent() -> None:
    for cause in ("CODE", "TEST"):
        finding = Outcome(_diagnosis(cause=cause, rationale="why")).finding()
        assert finding is not None and finding["code"] == f"DIAGNOSIS_{cause}"
    assert Outcome(_spec(None)).finding() is None  # a held question goes to the FDE
    assert Outcome(None).finding() is None


class _Client:
    def __init__(self, answer: Diagnosis | Exception) -> None:
        self.answer, self.calls = answer, []  # type: ignore[var-annotated]

    async def run(
        self, alias: str, prompt: str, output: type, context: Mapping[str, str], scope: LlmScope
    ) -> Any:
        self.calls.append((alias, prompt, dict(context)))
        if isinstance(self.answer, Exception):
            raise self.answer
        return SimpleNamespace(output=self.answer)


def _scope() -> LlmScope:
    return LlmScope(
        tenant_id=None,  # type: ignore[arg-type]
        project_id=None,  # type: ignore[arg-type]
        correlation_id="c",
        temporal_workflow_id="wf",
        activity_id="correct:x:diagnose",
    )


def _run(client: _Client, findings: Sequence[Mapping[str, Any]]) -> Outcome:
    diagnoser = Diagnoser(client)  # type: ignore[arg-type]
    return asyncio.run(
        diagnoser.run(_scope(), _definition(), findings, 0, DEFAULT_LIBRARY_REGISTRY)
    )


def test_pkg_dx_t05_the_model_gets_the_spec_and_findings_with_the_strong_alias() -> None:
    client = _Client(_diagnosis(cause="CODE", rationale="r"))
    out = _run(client, [{"gate": "REVIEW", "code": "REVIEW_SPEC_MISMATCH", "message": "m"}])
    [(alias, prompt, context)] = client.calls
    assert (alias, prompt) == ("sbam-reviewer", "diagnose-failure")
    assert set(context) == {"sub_skill", "findings", "attempt", "history"}
    assert out.diagnosis is not None and out.diagnosis.cause is Cause.CODE


def test_pkg_dx_t06_no_findings_or_a_model_that_cannot_answer_never_stops_the_build() -> None:
    client = _Client(_diagnosis(cause="CODE", rationale="r"))
    assert _run(client, []).diagnosis is None and client.calls == []
    failing = _Client(LlmTransportError("down"))  # the model could not answer: go on without it
    assert _run(failing, [{"gate": "REVIEW", "code": "X", "message": "m"}]).diagnosis is None


def test_pkg_dx_t09_a_spent_budget_or_a_programming_error_is_not_hidden() -> None:
    findings = [{"gate": "REVIEW", "code": "X", "message": "m"}]
    for error in (BudgetExceeded("cap"), RuntimeError("bug")):
        try:
            _run(_Client(error), findings)
        except type(error):
            continue
        raise AssertionError(f"{type(error).__name__} was swallowed")


def test_pkg_dx_t07_the_prompt_is_registered_and_the_request_has_four_blocks() -> None:
    prompt = PromptRegistry().get("diagnose-failure")
    assert (
        prompt.alias == "sbam-reviewer" and prompt.version == "1.1.0" and "flip-flop" in prompt.text
    )
    assert set(request_context(_definition(), [], 0)) == {
        "sub_skill",
        "findings",
        "attempt",
        "history",
    }


def test_pkg_dx_t08_the_reviewer_is_told_the_package_cannot_call_other_systems() -> None:
    assert "cannot call a CRM" in PACKAGE_MODE_NOTE
