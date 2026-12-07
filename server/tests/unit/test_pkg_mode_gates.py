"""Agent package mode (template fastmcp-loopy 1.1.0): the skeleton plus the agent's pkg_* modules.

The platform writes the two tool bodies (`glue_bodies`); the agent supplies whole modules. These
tests
assemble real bundles and run the real AST gates: a good package passes every gate, and each
rule that
keeps the action and check sides independent, the handoff writer single-sourced and reads constant
fails closed when one construct is added. Nothing generated is imported or executed.
"""

import ast
from typing import Any

import pytest
from codegen_cases import ms01_bodies, ms01_loop_spec, ms01_params
from sbam_contracts.build_dashboard import GateName, GateStatus
from sbam_workers.build.codegen import LoadedTemplate, load_template, render_skeleton
from sbam_workers.build.codegen.bundle import PACKAGE_FILES_FIELD, Assembled, assemble_bundle
from sbam_workers.build.codegen.package import glue_bodies
from sbam_workers.build.gates.ast_checks import MAX_FILE_BYTES, CheckResult, run_ast_checks
from sbam_workers.build.gates.ast_rules import run_rule_checks

SHARED = '''"""Shared helpers (both sides may use them)."""


def clean(text: str) -> str:
    return text.strip()
'''

ACTION_MAIN = '''"""The action's logic."""

from typing import Any

from . import state
from .pkg_shared_util import clean

COUNT_DEVICE = (
    "SELECT count(*) FROM investor_devices WHERE mobile_number = %s AND device_fingerprint = %s"
)


def run(mobile_number: str, otp_payload: str, device_fingerprint: str) -> dict[str, Any]:
    rows = state.read_rows(COUNT_DEVICE, (clean(mobile_number), device_fingerprint))
    seen = int(rows[0][0]) if rows else 0
    ok = bool(otp_payload) and seen == 0
    return {
        "auth_status": "AUTHENTICATED" if ok else "DENIED",
        "user_role": "investor" if ok else "",
        "jwt_token": "",
        "iteration_pass": 1,
        "device_fingerprint": device_fingerprint,
        "otp_match": ok,
        "access_scope": "investor" if ok else "none",
    }
'''

CHECK_MAIN = '''"""The check's own verdict, reached without the action's code."""

from typing import Any

from .pkg_shared_util import clean


def run(mobile_number: str, otp_payload: str, device_fingerprint: str) -> dict[str, Any]:
    return {"otp_match": bool(clean(otp_payload)), "policy_violation": False}
'''

GOOD: dict[str, str] = {
    "pkg_shared_util.py": SHARED,
    "pkg_action_main.py": ACTION_MAIN,
    "pkg_check_main.py": CHECK_MAIN,
}


@pytest.fixture(scope="module")
def template() -> LoadedTemplate:
    return load_template("fastmcp-loopy", "1.1.0")


def build(template: LoadedTemplate, package: dict[str, str]) -> Assembled:
    params = ms01_params()
    bodies: dict[str, Any] = glue_bodies(params, ms01_bodies()["state_queries"])
    bodies[PACKAGE_FILES_FIELD] = package
    return assemble_bundle(
        template,
        render_skeleton(template, params),
        bodies,
        params.get("fresh_state", []),
        ms01_loop_spec(),
    )


def gates(template: LoadedTemplate, package: dict[str, str]) -> dict[GateName, CheckResult]:
    out = build(template, package)
    assert out.bundle is not None, out.findings
    files = dict(out.bundle.files)
    params = ms01_params()
    skeleton = render_skeleton(template, params)
    results = list(run_ast_checks(files, skeleton, template, params))
    trees = {n: ast.parse(b) for n, b in files.items() if n.endswith(".py")}
    results += list(run_rule_checks(trees, params, template, ()))
    return {r.gate: r for r in results}


def failed(results: dict[GateName, CheckResult]) -> dict[GateName, set[str]]:
    return {
        g: {f.code for f in r.findings} for g, r in results.items() if r.status is GateStatus.FAILED
    }


def test_pkg_t01_template_handoff_fills_declared_columns(template: LoadedTemplate) -> None:
    out = build(template, GOOD)
    assert out.bundle is not None
    handoff = out.bundle.files["state_handoff.py"].decode()
    assert (
        "(skill_id, payload, iteration_pass, device_fingerprint, otp_match, access_scope) "
        "VALUES (%s, %s, %s, %s, %s, %s)"
    ) in handoff
    state = out.bundle.files["state.py"].decode()
    assert "def read_rows(" in state and "exactly one %s per parameter" in state


def test_pkg_t02_good_package_passes_every_gate(template: LoadedTemplate) -> None:
    results = gates(template, GOOD)
    assert failed(results) == {}, {g: [f.message for f in r.findings] for g, r in results.items()}
    assert all(r.status is GateStatus.PASSED for r in results.values())


def test_pkg_t03_bundle_holds_the_package_files(template: LoadedTemplate) -> None:
    out = build(template, GOOD)
    assert out.bundle is not None
    assert set(GOOD) <= set(out.bundle.files)
    assert out.bundle.files["action_tool.py"].decode().count("pkg_action_main.run(") == 1
    assert "pkg_check_main" not in out.bundle.files["action_tool.py"].decode()
    assert "pkg_action_main" not in out.bundle.files["check_tool.py"].decode()


def test_pkg_t04_a_long_module_fits_within_the_bundle_caps(template: LoadedTemplate) -> None:
    text = "\n".join(f"V{i} = {i}" for i in range(6000)) + "\n"
    assert len(text) < MAX_FILE_BYTES  # far under the per-file cap, which still applies
    out = build(template, {**GOOD, "pkg_shared_big.py": text})
    assert out.bundle is not None


def test_pkg_t05_bad_module_name_is_a_finding(template: LoadedTemplate) -> None:
    out = build(template, {**GOOD, "helpers.py": "X = 1\n"})
    assert out.bundle is None and any("helpers.py" in f.file for f in out.findings)


def test_pkg_t06_unparsable_module_is_a_finding(template: LoadedTemplate) -> None:
    out = build(template, {**GOOD, "pkg_shared_util.py": "def clean(:\n"})
    assert out.bundle is None and any(f.file == "pkg_shared_util.py" for f in out.findings)


def test_pkg_t07_check_may_not_import_the_action_side(template: LoadedTemplate) -> None:
    bad = {
        **GOOD,
        "pkg_check_main.py": CHECK_MAIN.replace(
            "from .pkg_shared_util import clean",
            "from . import pkg_action_main\nfrom .pkg_shared_util import clean",
        ),
    }
    res = failed(gates(template, bad))
    assert GateName.AST_IMPORTS in res or GateName.AST_DECOUPLING in res


def test_pkg_t08_check_reaches_the_action_through_a_shared_module(template: LoadedTemplate) -> None:
    sneaky = {
        **GOOD,
        "pkg_shared_util.py": SHARED + "\nfrom . import pkg_action_main\n",
    }
    res = failed(gates(template, sneaky))
    assert GateName.AST_IMPORTS in res  # a shared module may not import an action module


def test_pkg_t09_package_module_may_not_write_the_handoff(template: LoadedTemplate) -> None:
    bad = {
        **GOOD,
        "pkg_action_main.py": ACTION_MAIN.replace(
            "from . import state\n", "from . import state, state_handoff\n"
        ),
    }
    assert GateName.AST_IMPORTS in failed(gates(template, bad))


def test_pkg_t10_select_must_be_a_constant(template: LoadedTemplate) -> None:
    bad = {
        **GOOD,
        "pkg_action_main.py": ACTION_MAIN.replace(
            "state.read_rows(COUNT_DEVICE, (clean(mobile_number), device_fingerprint))",
            "state.read_rows("
            'f"SELECT count(*) FROM investor_devices WHERE mobile_number = {mobile_number}", ())',
        ),
    }
    assert GateName.AST_SQL_SAFETY in failed(gates(template, bad))


def test_pkg_t11_select_is_held_to_the_state_query_rules(template: LoadedTemplate) -> None:
    bad = {
        **GOOD,
        "pkg_action_main.py": ACTION_MAIN.replace(
            "SELECT count(*) FROM investor_devices "
            "WHERE mobile_number = %s AND device_fingerprint = %s",
            "SELECT pg_sleep(%s) FROM investor_devices WHERE device_fingerprint = %s",
        ),
    }
    res = failed(gates(template, bad))
    assert "SQL_NOT_ALLOWED" in res.get(GateName.AST_SQL_SAFETY, set())


def test_pkg_t12_package_module_has_no_connection_to_execute_on(template: LoadedTemplate) -> None:
    bad = {
        **GOOD,
        "pkg_shared_util.py": SHARED + '\n\ndef peek(conn):\n    return conn.execute("SELECT 1")\n',
    }
    assert GateName.AST_SQL_SAFETY in failed(gates(template, bad))


def test_pkg_t13_forbidden_names_are_refused_in_package_modules(template: LoadedTemplate) -> None:
    bad = {
        **GOOD,
        "pkg_shared_util.py": SHARED + "\n\ndef boom(x: str) -> str:\n    return eval(x)\n",
    }
    assert GateName.AST_IMPORTS in failed(gates(template, bad))


def test_pkg_t14_while_loop_is_refused_in_package_modules(template: LoadedTemplate) -> None:
    bad = {
        **GOOD,
        "pkg_shared_util.py": SHARED + "\n\ndef spin() -> None:\n    while True:\n        pass\n",
    }
    assert GateName.AST_NO_MANUAL_LOOP in failed(gates(template, bad))


def test_pkg_t15_glue_needs_exactly_the_declared_fresh_state(template: LoadedTemplate) -> None:
    with pytest.raises(ValueError, match="state_queries must name exactly"):
        glue_bodies(ms01_params(), {"only_one": "SELECT 1 WHERE %s IS NULL"})


def _glue_params(**over: Any) -> dict[str, Any]:
    params = dict(ms01_params())
    params.update(over)
    return params


def test_pkg_t16_glue_returns_a_real_handoff_id_and_no_unused_variable() -> None:
    glue = glue_bodies(ms01_params(), ms01_bodies()["state_queries"])
    assert "state_handoff_id': handoff_id" in glue["action_body"].replace('"', "'")
    assert 'handoff_id = "HO-"' in glue["action_body"]


def test_pkg_t17_glue_with_no_gate_outputs_or_fields_assigns_nothing_unused() -> None:
    params = _glue_params(gate_outputs=[], required_fields=[], fresh_state=[])
    params["outputs"] = [{"name": "state_handoff_id", "type": "string", "required": False}]
    glue = glue_bodies(params, {})
    assert "result =" not in glue["action_body"] and "result =" not in glue["check_body"]
    assert glue["check_body"].strip().endswith("return {}")
    import ast as _ast

    for body in (glue["action_body"], glue["check_body"]):
        _ast.parse("def f():\n" + "\n".join("    " + line for line in body.splitlines()))
