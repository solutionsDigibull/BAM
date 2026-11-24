"""#914 (WG-33) the mock upstream answers an unseen `sbam-codegen` prompt itself: the bodies of a
Sub-Skill, the DDL of its tables and the UI text. Each answer is built from the data blocks of the
prompt and goes through the real stage code and the real gates, and no model is called."""

import asyncio
import hashlib
import importlib
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
from fixtures import fixture_path
from llm_db import FakeBifrost, make_client, scope
from pydantic import BaseModel
from sbam_contracts import gate_expr
from sbam_contracts.isatvon14 import SubSkill, build_contracts
from sbam_workers.build.codegen import load_template, render_skeleton
from sbam_workers.build.codegen.bodies import (
    CodeBodies,
    generate_bodies,
    import_allowlist,
    request_context,
)
from sbam_workers.build.codegen.params import GATES_PARAM, SCHEMA_PARAM, params_from_parts
from sbam_workers.build.gates.ast_checks import run_ast_checks
from sbam_workers.build.gates.static_tools import run_bandit, run_black, run_mypy, run_ruff
from sbam_workers.build.schema_sql.activity import Loaded, build_schema
from sbam_workers.build.schema_sql.fragments import DdlFragment
from sbam_workers.build.ui_bundle import UiCopy
from sbam_workers.build.ui_stage import problems as ui_problems
from sbam_workers.build.ui_stage import usable
from sbam_workers.build.wiring import gates_text
from sbam_workers.isatvon.sub_skills import skill_ids
from sbam_workers.llm.client import compose
from sbam_workers.llm.registry import PromptRegistry

REPO = Path(__file__).resolve().parents[3]
BIFROST_DIR = REPO / "compose/bifrost"
FIXTURES = REPO / "server/tests/llm-mock"
ALIAS = "sbam-codegen"


def load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


srv = load("llm_mock_server_914_codegen", REPO / "compose/docker/llm-mock/server.py")


@pytest.fixture
def mock() -> Any:
    return srv.build(FIXTURES, BIFROST_DIR / "aliases.json")


class MockBifrost(FakeBifrost):
    """Bifrost in front of the mock provider (the alias goes to `<alias>-primary`)."""

    def __init__(self) -> None:
        super().__init__([])
        self.mock = srv.build(FIXTURES, BIFROST_DIR / "aliases.json")

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        status, answer = self.mock.chat({**body, "model": f"{body['model']}-primary"})
        return httpx.Response(status, json=answer)


def feature(n: int = 1, **over: Any) -> dict[str, Any]:
    base = {
        "id": f"F-MOCK-{n}",
        "name": f"Quote the request {n}",
        "trigger": "A new quote request arrives.",
        "action": "Price every BOM line.",
        "check": "Every line has a price.",
        "bound": {"max_attempts": 3, "on_exhaustion": "Escalate to the pricing lead"},
        "inputs_state": ["Quote request id", "Customer details from the email."],
        "tools": {"action": ["Price lines"], "check": ["Check prices"]},
        "tables": ["Quote lines"],
        "success_criteria": ["All lines are priced."],
    }
    return {**base, **over}


MACRO = {"macro_category": "MS01_Quoting", "name": "Quoting", "description": "Prices quotes."}


def raw_skills(*features: dict[str, Any]) -> list[dict[str, Any]]:
    """The Sub-Skills the isatvon mode writes, with SBAM's ids (as `finish` sets them)."""
    skills = [srv.sub_skill(f, MACRO) for f in features]
    ids = skill_ids("MS01_Quoting", [s["skill_metadata"]["skill_name"] for s in skills])
    for skill, skill_id in zip(skills, ids, strict=True):
        skill["skill_metadata"]["skill_id"] = skill_id
    return skills


def params_of(raw: dict[str, Any]) -> dict[str, Any]:
    contracts = build_contracts(SubSkill.model_validate(raw))
    return params_from_parts(
        raw["skill_metadata"]["skill_id"], raw["isatvon_definition"], contracts
    )


def request(prompt_id: str, **blocks: str) -> dict[str, Any]:
    user = "\n\n".join(f'<data name="{k}">\n{v}\n</data>' for k, v in blocks.items())
    return {
        "model": f"{ALIAS}-primary",
        "messages": [
            {"role": "system", "content": "Write it.\n\nJSON Schema:\n{}"},
            {"role": "user", "content": user or "(no documents)"},
        ],
        "metadata": {"prompt_id": prompt_id},
    }


def answer(mock: Any, body: dict[str, Any]) -> Any:
    status, reply = mock.chat(body)
    assert status == 200, reply
    return json.loads(reply["choices"][0]["message"]["content"])


class Fresh:
    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> "Fresh":
        return self

    def fetchone(self) -> None:
        return None


def run_files(files: dict[str, str], tmp: Path, name: str) -> Any:
    """Import the assembled package: (state, state_handoff, action_tool, check_tool)."""
    package = tmp / name
    package.mkdir()
    for file, text in files.items():
        (package / file).write_text(text, encoding="utf-8")
    (package / "__init__.py").write_text("", encoding="utf-8")
    sys.path.insert(0, str(tmp))
    try:
        return tuple(
            importlib.import_module(f"{name}.{m}")
            for m in ("state", "state_handoff", "action_tool", "check_tool")
        )
    finally:
        sys.path.remove(str(tmp))


def generate(raw: dict[str, Any], extra: dict[str, Any] | None = None) -> Any:
    template = load_template("fastmcp-loopy", "1.0.1")
    params = params_of(raw)
    skeleton = render_skeleton(template, params)
    client, _ = make_client(MockBifrost())
    full = {**params, GATES_PARAM: gates_text(raw), **(extra or {})}
    out = asyncio.run(generate_bodies(client, scope(), template, full, skeleton, ["fastmcp"]))
    return template, params, skeleton, out


def test_wg33_t20_codegen_is_marked_for_a_generated_answer() -> None:
    specs = json.loads((BIFROST_DIR / "aliases.json").read_text())
    assert [a for a, s in specs.items() if s.get("mock") == "codegen"] == [ALIAS]


def test_wg33_t21_bodies_pass_the_precheck_and_the_ast_gates(tmp_path: Path) -> None:
    for raw in raw_skills(feature(1), feature(2, tables=[])):
        template, params, skeleton, out = generate(raw)
        assert out.findings == (), out.findings
        assert out.files, "slots filled"
        files = {name: text.encode() for name, text in out.files.items()}
        results = run_ast_checks(files, skeleton, template, params)
        assert [r.status.value for r in results] == ["PASSED"] * 3, results
        for tool in (run_ruff, run_black, run_mypy, run_bandit):  # the static gate's own tools
            checked = tool(files)
            assert checked.status.value == "PASSED", (checked.gate, checked.findings)
        assert out.attempts == 1 and not out.cached


def test_wg33_t22_the_generated_code_runs_and_satisfies_the_loop_gates(tmp_path: Path) -> None:
    raw = raw_skills(feature(1))[0]
    _, params, _, out = generate(raw)
    state, handoff, action, check = run_files(dict(out.files), tmp_path, "pkg_t22")
    conn = Fresh()
    state.configure(conn)
    handoff.configure(conn)
    inputs = {f["name"]: "x" for f in params["inputs"]}
    done = action.__dict__[params["action_tool"]](**inputs)
    checked = check.__dict__[params["fixed_check_tool"]](**inputs)
    assert set(done) == {f["name"] for f in params["outputs"]}
    variables = raw["isatvon_definition"]["v_variables"]
    state_values = {"max_iterations": variables["max_iterations"]}

    def gate(text: str) -> bool:
        return gate_expr.evaluate(gate_expr.parse(text), inputs, state_values, checked)

    assert gate(variables["success_gate"]) is True
    assert gate(variables["escalation_condition"]) is False
    assert set(params["gate_outputs"]) <= set(checked)
    # an empty input fails the check: the loop would run to its bound and escalate (the test case)
    empty = {name: "" for name in inputs}
    failed = check.__dict__[params["fixed_check_tool"]](**empty)
    assert (
        gate_expr.evaluate(gate_expr.parse(variables["success_gate"]), empty, state_values, failed)
        is False
    )


def test_wg33_t23_a_gate_with_false_and_fresh_state_over_a_schema(tmp_path: Path) -> None:
    """The ISA14 MS01.1 sample: `otp_match == True AND policy_violation == False`, three fresh-state
    names the Workflow's tables hold."""
    raw = json.loads(fixture_path("isa14", "ms01_1_structured.json").read_text(encoding="utf-8"))
    ddl = (
        "CREATE TABLE investor_profiles (id bigserial PRIMARY KEY, mobile_number text, "
        "failed_login_attempts integer, active_devices integer, user_status text);"
    )
    _, params, _, out = generate(raw, {SCHEMA_PARAM: ddl})
    assert out.findings == (), out.findings
    queries = out.bodies.state_queries
    assert queries["user_status"] == (
        "SELECT user_status FROM investor_profiles WHERE mobile_number = %s"
    )
    state, handoff, _, check = run_files(dict(out.files), tmp_path, "pkg_t23")
    state.configure(Fresh())
    handoff.configure(Fresh())
    inputs = {f["name"]: "x" for f in params["inputs"]}
    checked = check.__dict__[params["fixed_check_tool"]](**inputs)
    assert (checked["otp_match"], checked["policy_violation"]) == (True, False)


def test_wg33_t24_a_fresh_state_name_without_a_column_is_left_out(mock: Any) -> None:
    manifest = {"inputs": [{"name": "request_id"}], "outputs": [], "gate_outputs": [],
                "required_fields": [], "fresh_state": ["risk_band", "missing"]}  # fmt: skip
    tables = "orders(id bigint, request_id text, risk_band text)"
    body = request("codegen-bodies", manifest=json.dumps(manifest), workflow_tables=tables)
    queries = answer(mock, body)["state_queries"]
    assert queries == {"risk_band": "SELECT risk_band FROM orders WHERE request_id = %s"}


def test_wg33_t25_the_schema_ddl_passes_the_real_schema_checks() -> None:
    skills = raw_skills(feature(1), feature(2, tables=["Quote lines", "customers"]))
    bifrost = MockBifrost()
    registry = PromptRegistry()

    def ask_for(skill: dict[str, Any]) -> Any:
        async def ask(context: Any, validate: Any) -> DdlFragment:
            messages, _ = compose(registry.get("schema-ddl"), DdlFragment, context)
            status, reply = bifrost.mock.chat(
                {
                    "model": f"{ALIAS}-primary",
                    "messages": messages,
                    "metadata": {"prompt_id": "schema-ddl"},
                }
            )
            assert status == 200, reply
            out = DdlFragment.model_validate_json(reply["choices"][0]["message"]["content"])
            assert validate(out) == (), validate(out)
            return out

        return ask

    asks = {s["skill_metadata"]["skill_id"]: ask_for(s) for s in skills}
    outcome = asyncio.run(build_schema(Loaded(skills, None, None), asks, lambda *_a, **_k: []))
    assert outcome.problems == [], outcome.problems
    assert {"quote_lines", "customers", "f_mock_1_handoff", "f_mock_2_handoff"} <= set(
        outcome.tables
    )
    assert "payload jsonb" in outcome.sql.lower() and "result_summary" in outcome.sql


def test_wg33_t26_the_ui_text_is_plain_and_only_for_ids_the_workflow_has(mock: Any) -> None:
    spec = {
        "name": "Quoting",
        "skills": [
            {
                "id": "MS01_Quoting",
                "sub_skills": [
                    {
                        "skill_id": "MS01.1_Quote_it",
                        "name": "Quote it",
                        "instructions": "Price every line, see <b>https://example.com</b> or `x`.",
                        "inputs": [],
                    },
                    {"skill_id": "MS01.2_Empty", "name": "", "instructions": "", "inputs": []},
                ],
            }
        ],
    }
    got = answer(mock, request("ui-copy", workflow=json.dumps(spec)))
    copy = UiCopy.model_validate(got)
    assert set(copy.sub_skills) == {"MS01.1_Quote_it"}  # nothing to say for the empty one
    assert set(copy.review_notes) == {"MS01_Quoting"}
    assert ui_problems(copy, {"MS01_Quoting"}, {"MS01.1_Quote_it"}) == ()
    assert usable(copy, {"MS01_Quoting"}, {"MS01.1_Quote_it"}) == copy
    assert "Price every line" in copy.sub_skills["MS01.1_Quote_it"].summary


def test_wg33_t27_no_data_or_another_prompt_is_still_a_missing_fixture(mock: Any) -> None:
    for body in (
        request("codegen-bodies"),
        request("codegen-bodies", manifest="not json"),
        request("schema-ddl", tables="[]"),
        request("ui-copy", workflow="{}"),
        request("correct-code", manifest="{}"),  # not a prompt of this mode
    ):
        status, reply = mock.chat(body)
        assert status == 422 and reply["error"]["code"] == "MOCK_FIXTURE_MISSING", body
    assert (
        mock.chat(request("schema-ddl", tables='["t"]'))[0] == 200
    )  # a table is enough for a script


def test_wg33_t28_the_answer_is_deterministic_and_a_recorded_fixture_wins(tmp_path: Path) -> None:
    raw = raw_skills(feature(1))[0]
    template = load_template("fastmcp-loopy", "1.0.1")
    params = params_of(raw)
    skeleton = render_skeleton(template, params)
    context = request_context(
        {**params, GATES_PARAM: gates_text(raw)},
        skeleton,
        import_allowlist(template.base_imports, ["fastmcp"]),
    )
    messages, _ = compose(PromptRegistry().get("codegen-bodies"), CodeBodies, context)
    body = {**request("codegen-bodies"), "messages": messages}
    mock = srv.build(FIXTURES, BIFROST_DIR / "aliases.json")
    first = answer(mock, body)
    assert answer(mock, body) == first
    CodeBodies.model_validate(first)
    recorded = {
        "action_body": "return {}",
        "check_body": "return {}",
        "state_queries": {},
        "helpers": "",
    }
    folder = tmp_path / ALIAS
    folder.mkdir()
    canonical = json.dumps(messages, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    (folder / "r.json").write_text(
        json.dumps(
            {
                "prompt_id": "codegen-bodies",
                "input_hash": hashlib.sha256(canonical.encode()).hexdigest(),
                "messages": messages,
                "valid": True,
                "response": recorded,
            }
        )
    )
    replay = srv.build(tmp_path, BIFROST_DIR / "aliases.json")
    assert answer(replay, body) == recorded


def test_wg33_t29_derived_names_never_hit_a_name_the_generator_refuses() -> None:
    """Inputs and tools named like a keyword, a builtin, a generated module or a Pydantic name."""
    template = load_template("fastmcp-loopy", "1.0.1")
    clashing = [
        "key",
        "id",
        "json",
        "copy",
        "model_x",
        "state",
        "class",
        "print",
        "payload",
        "status",
    ]
    names = [n for n in dir(BaseModel) if not n.startswith("_")]
    for k, name in enumerate([*clashing, *names]):
        f = feature(
            k, inputs_state=[name, "request id"], tools={"action": [name], "check": ["Check it"]}
        )
        skill = raw_skills(f)[0]
        render_skeleton(template, params_of(skill))  # validate_params: raises on a refused name
