"""Agent package mode through the Workflow's MCP server: tool -> glue -> the agent's module ->
database.

The server is generated with `database=True`, loaded with a fake FastMCP and a fake `psycopg`,
and its
registered tool is called. The whole chain runs in process: the skeleton's model, `action_tool.py`
(platform glue), `pkg_action_main.run` (the agent's code, reading through `state.read_rows`) and
`state_handoff.append`, which must insert the declared columns, in order, beside `skill_id` and
`payload`.
"""

import re
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from codegen_cases import ms01_bodies, ms01_loop_spec, ms01_params
from sbam_workers.build.codegen import load_template, render_skeleton
from sbam_workers.build.codegen.bundle import PACKAGE_FILES_FIELD, assemble_bundle
from sbam_workers.build.codegen.package import glue_bodies
from sbam_workers.build.workflow_server import (
    WorkflowServerBundle,
    WorkflowServerInput,
    build_bundle,
    render_server,
)
from test_pkg_mode_gates import GOOD
from test_wg10_workflow_server import FIRST, load_server, part, request


class FakeCursor:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.rows[0] if self.rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows


class FakeConn:
    """Answers the three fresh-state queries and the package's device count; records the INSERT."""

    def __init__(self, devices: int = 0) -> None:
        self.devices = devices
        self.inserts: list[tuple[str, tuple[Any, ...]]] = []

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> FakeCursor:
        text = " ".join(sql.split())
        if text.upper().startswith("INSERT"):
            self.inserts.append((text, params))
            return FakeCursor([])
        if "investor_devices" in text and "device_fingerprint" in text:
            return FakeCursor([(self.devices,)])  # the package's read_rows query
        return FakeCursor([("active",)])  # the three fresh-state queries (first column of a row)

    def __enter__(self) -> "FakeConn":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


@pytest.fixture(scope="module")
def package_bundle() -> WorkflowServerBundle:
    template = load_template("fastmcp-loopy", "1.1.0")
    params = ms01_params()
    bodies: dict[str, Any] = glue_bodies(params, ms01_bodies()["state_queries"])
    bodies[PACKAGE_FILES_FIELD] = dict(GOOD)
    out = assemble_bundle(
        template,
        render_skeleton(template, params),
        bodies,
        params.get("fresh_state", []),
        ms01_loop_spec(),
    )
    assert out.bundle is not None, out.findings
    files = dict(out.bundle.files)
    return build_bundle(request(files, skills=[part(files, FIRST)], database=True))


def load(bundle: WorkflowServerBundle, root: Path, conn: FakeConn, mp: pytest.MonkeyPatch) -> Any:
    fake = types.ModuleType("psycopg")
    fake.connect = lambda *a, **k: conn  # type: ignore[attr-defined]
    fake.Connection = FakeConn  # type: ignore[attr-defined]
    mp.setitem(sys.modules, "psycopg", fake)
    mp.setenv("WORKFLOW_DATABASE_URL", "host=fake")
    return load_server(bundle, root, mp)


def test_pkg_ws_t01_the_server_ships_the_package_and_opens_a_database(
    package_bundle: WorkflowServerBundle,
) -> None:
    server = package_bundle.files["server.py"].decode()
    assert "def _database()" in server and "_CONN = _database()" in server
    assert "_state.configure(_CONN)" in server and "_state_handoff.configure(_CONN)" in server
    skill_files = [p for p in package_bundle.files if p.startswith("skills/MS01_1/")]
    assert {"skills/MS01_1/pkg_action_main.py", "skills/MS01_1/pkg_check_main.py"} <= set(
        skill_files
    )


def test_pkg_ws_t02_the_tool_runs_the_agents_module_and_writes_the_declared_columns(
    package_bundle: WorkflowServerBundle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = FakeConn(devices=0)
    server = load(package_bundle, tmp_path, conn, monkeypatch)
    action = next(fn for name, fn in server.mcp.tools.items() if name.endswith("__action"))
    result = action(mobile_number=" 98765 ", otp_payload="123456", device_fingerprint="dev-1")
    assert result["auth_status"] == "AUTHENTICATED" and result["user_role"] == "investor"
    [(sql, params)] = conn.inserts
    assert sql.startswith(
        "INSERT INTO auth_event_audit_handoff (skill_id, payload, iteration_pass,"
    )
    assert params[2:] == (1, "dev-1", True, "investor")  # real columns, in declared order
    assert '"access_scope": "investor"' in params[1]  # the payload is kept for audit


def test_pkg_ws_t03_the_agents_read_decides_the_outcome(
    package_bundle: WorkflowServerBundle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = FakeConn(devices=2)  # the device is already known: the package must deny
    server = load(package_bundle, tmp_path, conn, monkeypatch)
    action = next(fn for name, fn in server.mcp.tools.items() if name.endswith("__action"))
    result = action(mobile_number="98765", otp_payload="123456", device_fingerprint="dev-1")
    assert result["auth_status"] == "DENIED" and conn.inserts[0][1][-1] == "none"


def test_pkg_ws_t04_the_check_runs_the_agents_check_module(
    package_bundle: WorkflowServerBundle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = FakeConn()
    server = load(package_bundle, tmp_path, conn, monkeypatch)
    check = next(fn for name, fn in server.mcp.tools.items() if name.endswith("__check"))
    result = check(mobile_number="98765", otp_payload="123456", device_fingerprint="dev-1")
    assert result == {"otp_match": True, "policy_violation": False} and conn.inserts == []


def test_pkg_ws_t05_database_code_is_off_by_default() -> None:
    assert WorkflowServerInput.__dataclass_fields__["database"].default is False
    assert "psycopg" not in render_server([], "Plain Workflow")


def test_pkg_ws_t06_the_tools_connect_as_a_limited_role_not_the_superuser() -> None:
    source = render_server([], "Plain Workflow", database=True)
    # the rendered text is wrapped and long strings are split in two literals: join them to compare
    flat = " ".join(re.sub(r'"\s+"', "", source).split())
    # the superuser only applies schema.sql and creates the application role...
    assert source.count("user=postgres") == 1
    assert "CREATE ROLE workflow_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS" in flat
    # ...DML on tables and use of sequences are the only rights it gets...
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public" in flat
    assert "GRANT ALL" not in source
    # ...and the connection the tools share is the limited role's
    assert "user=workflow_app dbname=postgres" in source
    assert source.index("user=workflow_app") > source.index("CREATE ROLE workflow_app")


def test_pkg_ws_t07_agent_mode_is_the_codegen_mode_variable_and_off_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sbam_workers.build.codegen.package import agent_mode

    monkeypatch.delenv("SBAM_CODEGEN_MODE", raising=False)
    assert agent_mode() is False
    monkeypatch.setenv("SBAM_CODEGEN_MODE", "model")
    assert agent_mode() is False
    monkeypatch.setenv("SBAM_CODEGEN_MODE", "agent")
    assert agent_mode() is True
