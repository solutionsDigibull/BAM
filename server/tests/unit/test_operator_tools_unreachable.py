"""The operator tools (tenant lifecycle, erasure) are exempt from the customer-command contract ONLY
because nothing that serves a request or runs as a worker can reach them (ADR 0049)."""

import ast
from pathlib import Path

API = Path(__file__).resolve().parents[2] / "api" / "sbam_api"
WORKERS = Path(__file__).resolve().parents[2] / "workers" / "sbam_workers"
TOOLS = {
    "sbam_api.identity.tenant_admin",
    "sbam_api.identity.tenant_cli",
    "sbam_api.identity.erasure",
    "sbam_api.identity.keycloak_erasure",
    "sbam_api.identity.repositories.tenant_admin",
    "sbam_api.identity.repositories.erasure",
    "sbam_api.super_admin.admin",
    "sbam_api.financial_reservations.terminal_admin",
}
TOOL_FILES = {m.removeprefix("sbam_api.").replace(".", "/") + ".py" for m in TOOLS}


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found |= {f"{node.module}.{a.name}" for a in node.names}
        elif isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
    return found


def test_no_route_worker_or_service_module_imports_an_operator_tool() -> None:
    offenders = []
    for root in (API, WORKERS):
        for path in root.rglob("*.py"):
            rel = path.relative_to(API.parent).as_posix() if root == API else str(path)
            if rel.removeprefix("sbam_api/") in TOOL_FILES:
                continue  # the tools may import each other
            if _imports(path) & TOOLS:
                offenders.append(str(path))
    assert offenders == [], f"operator tools reachable from: {offenders}"


def test_the_tools_exist_so_the_guard_is_not_vacuous() -> None:
    for module in TOOLS:
        assert (API.parent / (module.replace(".", "/") + ".py")).is_file(), module
