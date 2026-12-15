"""Guard: a test module that uses the joined harness's `world` fixture must import it.

`joined_pg_harness.world` is a fixture re-exported from `test_db_routing_on_postgres`; pytest only
sees it in a module that has the name. `ruff --fix` (F401) once stripped the import from seven files
(9667eec8). Alone they then ERROR with "fixture 'world' not found"; in the combined PG gate they
silently got another module's `world` (a `pytest_plugins` promotion from
test_fixed_login_security_postgres) and failed with `'World' object has no attribute 'root'`.
No PostgreSQL needed: this reads the source."""

import ast
from pathlib import Path

API_TESTS = Path(__file__).resolve().parents[1] / "api"


def _uses_world(tree: ast.Module) -> bool:
    return any(
        isinstance(n, ast.arg) and n.arg == "world"
        for fn in ast.walk(tree)
        if isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef)
        for n in fn.args.args + fn.args.kwonlyargs
    )


def _imports_world_from_harness(tree: ast.Module) -> bool:
    return any(
        isinstance(n, ast.ImportFrom)
        and n.module == "joined_pg_harness"
        and any(a.name == "world" for a in n.names)
        for n in tree.body
    )


def _harness_users() -> list[Path]:
    return [
        p
        for p in sorted(API_TESTS.glob("test_*.py"))
        if "from joined_pg_harness import" in p.read_text()
    ]


def test_jw01_every_joined_pg_module_that_takes_world_imports_it() -> None:
    users = _harness_users()
    assert len(users) >= 20  # the glob found the joined suites, not nothing
    missing = []
    for path in users:
        tree = ast.parse(path.read_text())
        if _uses_world(tree) and not _imports_world_from_harness(tree):
            missing.append(path.name)
    assert not missing, f"import `world` from joined_pg_harness in: {missing}"


def test_jw02_the_check_flags_a_module_that_forgot_the_import() -> None:
    forgot = ast.parse(
        "from joined_pg_harness import World\ndef test_x(world: World) -> None: ...\n"
    )
    has = ast.parse(
        "from joined_pg_harness import World, world\ndef test_x(world: World) -> None: ...\n"
    )
    assert _uses_world(forgot) and not _imports_world_from_harness(forgot)
    assert _uses_world(has) and _imports_world_from_harness(has)
