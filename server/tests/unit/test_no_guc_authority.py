"""The target architecture trusts no caller-settable GUC: no code path sets `app.*` settings and the
legacy bypass module is gone (replaces the #440 GUC plumbing tests)."""

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def sources() -> list[Path]:
    paths = [*(ROOT / "api/sbam_api").rglob("*.py"), *(ROOT / "workers/sbam_workers").rglob("*.py")]
    return [p for p in paths if "migrations" not in p.parts]


def test_the_guc_module_and_its_bypass_are_gone() -> None:
    assert importlib.util.find_spec("sbam_api.db.tenant_guc") is None
    with pytest.raises(ModuleNotFoundError):
        __import__("sbam_api.db.tenant_guc")


def test_no_runtime_code_sets_or_reads_an_app_setting() -> None:
    pattern = re.compile(r"set_config\(\s*'app\.|current_setting\(\s*'app\.|app\.rls_bypass")
    offenders = [str(p.relative_to(ROOT)) for p in sources() if pattern.search(p.read_text())]
    assert offenders == []


def test_operator_scope_is_only_a_session_marker_and_leaves_no_trace() -> None:
    from sbam_api.db.operator_scope import OPERATOR_KEY, operator_scope

    class FakeSession:
        def __init__(self) -> None:
            self.info: dict[str, object] = {}

    session = FakeSession()
    with operator_scope(session, "test"):  # type: ignore[arg-type]
        assert session.info[OPERATOR_KEY] is True
    assert OPERATOR_KEY not in session.info
    with pytest.raises(RuntimeError), operator_scope(session, "test"):  # type: ignore[arg-type]
        raise RuntimeError("boom")
    assert OPERATOR_KEY not in session.info
