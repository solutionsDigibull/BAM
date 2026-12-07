"""Agent package mode: the worker side of `generate_bodies` (AgentRunner) with a fake sidecar.

No network and no model: a fake client returns the files an agent would write. The stage turns them
into the same `bodies` JSON the assembler reads (platform glue plus `package_files`), the pre-check
rejects what BAM's allowlist rejects, and the assembled bundle passes the real AST gates.
"""

import ast
import asyncio
import uuid
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest
from codegen_cases import ms01_bodies, ms01_loop_spec, ms01_params
from sbam_api.isatvon.service import sow_not_approved
from sbam_contracts.build import BuildStageInput
from sbam_contracts.build_dashboard import GateName, GateStatus
from sbam_workers.build import agent_stage
from sbam_workers.build.agent_stage import (
    SOW_UNAVAILABLE,
    AgentClient,
    AgentResult,
    AgentRunner,
    approved_sow_text,
    contract_files,
)
from sbam_workers.build.codegen import load_template, render_skeleton
from sbam_workers.build.codegen.bodies import BodyFindingCode
from sbam_workers.build.codegen.bundle import assemble_bundle
from sbam_workers.build.gates.ast_checks import run_ast_checks
from sbam_workers.build.gates.ast_rules import run_rule_checks
from temporalio.exceptions import ApplicationError
from test_pkg_mode_gates import GOOD


class FakeClient(AgentClient):
    def __init__(self, result: AgentResult) -> None:
        super().__init__("http://agent.invalid", "secret")
        self.result = result
        self.calls: list[tuple[str, str, dict[str, str]]] = []

    def generate(self, job_id: str, mode: str, files: Mapping[str, str]) -> AgentResult:
        self.calls.append((job_id, mode, dict(files)))
        return self.result


class FakeContext:
    async def files(self, inp: BuildStageInput) -> dict[str, str]:
        return {"sow.md": "# SOW\n", "docs/rules.md": "rule R-01\n"}


def stage_input() -> BuildStageInput:
    fields = BuildStageInput.model_fields
    values: dict[str, Any] = {name: uuid.uuid4() for name in fields if name.endswith("_id")}
    if "correlation_id" in fields:
        values["correlation_id"] = "test"
    values.update(build_no=1, cycle=0, attempt=0)
    return BuildStageInput(**values)


def run(result: AgentResult) -> tuple[Any, FakeClient]:
    client = FakeClient(result)
    runner = AgentRunner(client, FakeContext())  # type: ignore[arg-type]
    return asyncio.run(runner.bodies(stage_input(), ms01_params())), client


def good_result(**over: Any) -> AgentResult:
    return AgentResult(
        files=over.get("files", dict(GOOD)),
        state_queries=over.get("state_queries", ms01_bodies()["state_queries"]),
        notes="",
    )


def test_agent_t01_good_package_becomes_glue_plus_package_files() -> None:
    built, client = run(good_result())
    assert built.findings == []
    assert set(GOOD) == set(built.bodies["package_files"])
    assert "pkg_action_main.run(" in built.bodies["action_body"]
    assert "pkg_check_main.run(" in built.bodies["check_body"]
    _job_id, mode, files = client.calls[0]
    assert mode == "generate" and "manifest.json" in files and "schema.sql" in files
    assert {"sow.md", "docs/rules.md"} <= set(files)  # the agent also gets the SOW and documents


def test_agent_t02_stored_bodies_assemble_and_pass_the_gates() -> None:
    built, _ = run(good_result())
    template = load_template("fastmcp-loopy", "1.1.0")
    params = ms01_params()
    out = assemble_bundle(
        template,
        render_skeleton(template, params),
        built.bodies,
        params.get("fresh_state", []),
        ms01_loop_spec(),
    )
    assert out.bundle is not None, out.findings
    files = dict(out.bundle.files)
    results = list(run_ast_checks(files, render_skeleton(template, params), template, params))
    trees = {n: ast.parse(b) for n, b in files.items() if n.endswith(".py")}
    results += list(run_rule_checks(trees, params, template, ()))
    assert all(r.status is GateStatus.PASSED for r in results), {
        r.gate: [f.message for f in r.findings]
        for r in results
        if r.status is not GateStatus.PASSED
    }
    assert GateName.AST_SKELETON in {r.gate for r in results}


def test_agent_t03_missing_entry_point_is_a_finding() -> None:
    files = {k: v for k, v in GOOD.items() if k != "pkg_check_main.py"}
    built, _ = run(good_result(files=files))
    assert BodyFindingCode.PACKAGE_ENTRY_MISSING in {f.code for f in built.findings}


def test_agent_t04_forbidden_builtin_is_rejected_by_the_allowlist() -> None:
    files = {
        **GOOD,
        "pkg_shared_util.py": GOOD["pkg_shared_util.py"] + "\nX = getattr(int, 'real')\n",
    }
    built, _ = run(good_result(files=files))
    assert any("getattr" in f.message for f in built.findings)


def test_agent_t05_class_definitions_are_advisory_not_findings() -> None:
    files = {
        **GOOD,
        "pkg_shared_util.py": GOOD["pkg_shared_util.py"] + "\n\nclass Box:\n    n: int = 0\n",
    }
    built, _ = run(good_result(files=files))
    assert built.findings == []


def test_agent_t06_state_queries_must_match_the_declared_names() -> None:
    built, _ = run(good_result(state_queries={"nope": "SELECT 1 WHERE %s IS NULL"}))
    assert BodyFindingCode.STATE_QUERY_INVALID in {f.code for f in built.findings}


def test_agent_t07_contract_files_carry_the_handoff_and_the_schema() -> None:
    files = contract_files(ms01_params())
    manifest = files["manifest.json"]
    assert '"required_fields"' in manifest and "auth_event_audit_handoff" in manifest
    assert "schema.sql" in files


def test_agent_t08_bad_package_name_is_a_finding() -> None:
    built, _ = run(good_result(files={**GOOD, "evil.py": "X = 1\n"}))
    assert any(f.field == "file:evil.py" for f in built.findings)


def test_agent_t09_failed_sidecar_is_an_application_error() -> None:
    from temporalio.exceptions import ApplicationError

    class Down(AgentClient):
        def generate(self, job_id: str, mode: str, files: Mapping[str, str]) -> AgentResult:
            raise ApplicationError("down", type="AgentFailed")

    runner = AgentRunner(Down("http://x", "s"), FakeContext())  # type: ignore[arg-type]
    with pytest.raises(ApplicationError):
        asyncio.run(runner.bodies(stage_input(), ms01_params()))


def test_agent_t10_correct_mode_sends_the_previous_package_and_the_findings() -> None:
    client = FakeClient(good_result())
    runner = AgentRunner(client, FakeContext())  # type: ignore[arg-type]
    findings = [{"gate": "AST_IMPORTS", "code": "IMPORT_NOT_ALLOWED", "file": "pkg_check_main.py"}]
    built = asyncio.run(
        runner.bodies(
            stage_input(),
            ms01_params(),
            mode="correct",
            previous=dict(GOOD),
            findings=findings,
        )
    )
    _job, mode, files = client.calls[0]
    assert mode == "correct" and "previous/pkg_action_main.py" in files
    assert "IMPORT_NOT_ALLOWED" in files["findings.json"]
    assert built.findings == [] and set(GOOD) == set(built.bodies["package_files"])


def test_agent_t11_trace_id_fits_the_code_attempts_column() -> None:
    """code_attempts.trace_id is varchar(64): a real run failed on a longer id (found live)."""
    built, _ = run(good_result())
    assert built.trace_id.startswith("agent:") and len(built.trace_id) <= 64


class _Workflows:
    """A stand-in for `WorkflowRepository`: `found` is what `.get()` returns."""

    found: Any = None

    def __init__(self, session: Any, ctx: Any) -> None:
        pass

    def get(self, workflow_id: Any) -> Any:
        return self.found


def _sow_input() -> Any:
    return SimpleNamespace(
        tenant_id=uuid.uuid4(), project_id=uuid.uuid4(), workflow_id=uuid.uuid4()
    )


def test_pkg_as_t10_a_missing_workflow_or_unapproved_sow_stops_the_build_with_a_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(agent_stage, "WorkflowRepository", _Workflows)
    _Workflows.found = None  # the Workflow is gone
    with pytest.raises(ApplicationError) as gone:
        approved_sow_text(object(), object(), _sow_input())  # type: ignore[arg-type]
    assert gone.value.type == SOW_UNAVAILABLE and gone.value.non_retryable

    _Workflows.found = SimpleNamespace(sow_version_id=uuid.uuid4())

    def not_approved(*args: Any) -> Any:
        raise sow_not_approved()

    monkeypatch.setattr(agent_stage, "require_approved_sow", not_approved)
    with pytest.raises(ApplicationError) as stale:  # a newer SOW was approved since
        approved_sow_text(object(), object(), _sow_input())  # type: ignore[arg-type]
    assert stale.value.type == SOW_UNAVAILABLE and stale.value.non_retryable
    assert "SOW_NOT_APPROVED" in str(stale.value)


def test_pkg_as_t11_the_approved_sow_is_returned_and_other_errors_are_not_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(agent_stage, "WorkflowRepository", _Workflows)
    _Workflows.found = SimpleNamespace(sow_version_id=uuid.uuid4())
    version = SimpleNamespace(structured={"title": "Lead flow", "modules": ["Score"]})
    monkeypatch.setattr(agent_stage, "require_approved_sow", lambda *a: version)
    text = approved_sow_text(object(), object(), _sow_input())  # type: ignore[arg-type]
    assert "Lead flow" in text and "Score" in text

    def database_down(*args: Any) -> Any:
        raise RuntimeError("connection lost")

    monkeypatch.setattr(agent_stage, "require_approved_sow", database_down)
    with pytest.raises(RuntimeError):  # not turned into a placeholder: Temporal retries it
        approved_sow_text(object(), object(), _sow_input())  # type: ignore[arg-type]
