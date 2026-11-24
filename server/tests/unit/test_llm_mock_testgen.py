"""#914 (WG-33) the mock upstream answers an unseen `sbam-testgen` prompt itself: three cases built
from the Sub-Skill's input schema, which the bodies of the codegen mode behave to. The cases go
through the real `generate` (schema check, case rules) and are run against the generated code, and
no model is called."""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from llm_db import make_client, scope
from sbam_contracts import gate_expr
from sbam_contracts.testgen import CaseKind, ExpectedTerminal
from sbam_workers.test.testgen import allowed_kinds, generate
from test_llm_mock_codegen import (
    BIFROST_DIR,
    FIXTURES,
    MockBifrost,
    feature,
    raw_skills,
    run_files,
    srv,
)
from test_llm_mock_codegen import generate as generate_code
from test_llm_mock_codegen import request as codegen_request


@pytest.fixture
def mock() -> Any:
    return srv.build(FIXTURES, BIFROST_DIR / "aliases.json")


def request(prompt_id: str, **blocks: str) -> dict[str, Any]:
    return {**codegen_request(prompt_id, **blocks), "model": "sbam-testgen-primary"}


def cases_for(raw: dict[str, Any]) -> Any:
    client, _ = make_client(MockBifrost())
    return asyncio.run(generate(client, scope(), raw)).output


def test_wg33_t30_testgen_is_marked_for_a_generated_answer() -> None:
    specs = json.loads((BIFROST_DIR / "aliases.json").read_text())
    assert [a for a, s in specs.items() if s.get("mock") == "testgen"] == ["sbam-testgen"]


def test_wg33_t31_the_cases_pass_the_real_schema_and_case_rules() -> None:
    for raw in raw_skills(feature(1), feature(2, tables=[]), feature(3, inputs_state=["a", "b"])):
        out = cases_for(raw)  # `generate` re-asks on any check_output line, so it got none
        assert [c.kind for c in out.cases] == [
            CaseKind.PASS_FIRST,
            CaseKind.ESCALATION,
            CaseKind.EDGE,
        ]
        assert {c.kind for c in out.cases} <= set(allowed_kinds(raw))
        assert all(c.initial_state == [] and c.assertions == [] for c in out.cases)
        required = raw["isatvon_definition"]["s_source"]["required_inputs"]
        assert all(set(c.input) == set(required) for c in out.cases)


def test_wg33_t32_each_case_ends_where_the_generated_code_takes_it(tmp_path: Path) -> None:
    """The loop of the harness on the generated bodies: a pass runs the action and the check, the
    success gate ends it, else the bound escalates. Every case ends in the terminal it expects."""
    raw = raw_skills(feature(1))[0]
    _, params, _, built = generate_code(raw)
    state, handoff, action, check = run_files(dict(built.files), tmp_path, "pkg_t32")
    out = cases_for(raw)
    variables = raw["isatvon_definition"]["v_variables"]
    gate = gate_expr.parse(variables["success_gate"])
    conn = type("Conn", (), {"execute": lambda self, *a: self, "fetchone": lambda self: None})()
    state.configure(conn)
    handoff.configure(conn)
    for case in out.cases:
        terminal, passes = ExpectedTerminal.ESCALATED, variables["max_iterations"]
        for number in range(1, variables["max_iterations"] + 1):
            returned = action.__dict__[params["action_tool"]](**case.input)
            # the suite's `state_handoff_id` assertion: the tool returns a non-empty id (WG33-T46)
            assert returned.get("state_handoff_id"), case.name
            checked = check.__dict__[params["fixed_check_tool"]](**case.input)
            if gate_expr.evaluate(gate, case.input, {"max_iterations": 3}, checked):
                terminal, passes = ExpectedTerminal.SUCCESS, number
                break
        assert terminal is case.expected_terminal, case.name
        assert passes == (1 if terminal is ExpectedTerminal.SUCCESS else 3), case.name


def test_wg33_t33_the_answer_is_deterministic(mock: Any) -> None:
    schema = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}
    body = request("testgen", input_schema=json.dumps(schema))
    status, first = mock.chat(body)
    assert status == 200
    assert mock.chat(body)[1]["choices"] == first["choices"]


def test_wg33_t34_a_schema_with_nothing_to_escalate_on_is_still_a_missing_fixture(
    mock: Any,
) -> None:
    only_number = {"properties": {"n": {"type": "integer"}}, "required": ["n"]}
    for blocks in ({}, {"input_schema": "nope"}, {"input_schema": json.dumps(only_number)}):
        status, reply = mock.chat(request("testgen", **blocks))
        assert status == 422 and reply["error"]["code"] == "MOCK_FIXTURE_MISSING", blocks
    status, reply = mock.chat(request("other"))
    assert status == 422 and reply["error"]["code"] == "MOCK_FIXTURE_MISSING"
