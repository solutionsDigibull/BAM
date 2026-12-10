"""Frozen0096 SQL/metadata/lineage checks; do not claim PL/pgSQL or actual roles execute."""

import ast
import importlib
import re
from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from sbam_api.db.base import Base
from sbam_api.db.migrate import config
from sbam_api.financial_reservations import terminal_security_sql
from sbam_api.tenancy.exposure_specs import exposure_for
from sbam_api.tenancy.policy_catalog import Classification, policy_for
from sqlalchemy import create_mock_engine
from sqlalchemy.schema import CreateIndex, CreateTable
from test_scope_lineage import _tables

M = importlib.import_module("sbam_api.migrations.versions.0096_terminal_finance_resolution")
assert M.__file__ is not None
MIGRATION_PATH = Path(M.__file__)


def normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def test_terminal_sql01_single_successor_head_and_stable_parent() -> None:
    scripts = ScriptDirectory.from_config(config())
    heads = scripts.get_heads()
    assert len(heads) == 1
    assert M.revision in {
        revision.revision for revision in scripts.walk_revisions(base="base", head=heads[0])
    }
    assert len(M.revision) <= 32
    assert M.down_revision == "0099_derivative_lineage"


def test_terminal_sql02_all_six_frozen_tables_match_discovered_metadata() -> None:
    _tables()
    pg = create_mock_engine("postgresql://", lambda *a, **k: None).dialect
    statements = []
    for name in M.RELATIONS:
        t = Base.metadata.tables["sbam." + name]
        statements.append(normalize(str(CreateTable(t).compile(dialect=pg))))
        statements.extend(normalize(str(CreateIndex(i).compile(dialect=pg))) for i in t.indexes)
    assert sorted(statements) == sorted(normalize(s) for s in M.TABLES)


def test_terminal_sql03_provider_is_snapshotted_not_imported_by_historical_revision() -> None:
    assert [normalize(s) for s in M.TERMINAL_FUNCTIONS] == [
        normalize(s) for s in terminal_security_sql.FUNCTIONS
    ]
    source = MIGRATION_PATH.read_text()
    assert "import terminal_security_sql" not in source and "from sbam_api" not in source
    assert "GRANT EXECUTE" not in source


def test_terminal_sql04_parent_guard_snapshots_are_real_old_source() -> None:
    old = {}
    root = MIGRATION_PATH.parent
    for filename in ("0094_financial_reservations.py", "0095_llm_admission_foundation.py"):
        for node in ast.walk(ast.parse((root / filename).read_text())):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and node.value.startswith("CREATE FUNCTION sbam.")
            ):
                name = node.value.split("sbam.", 1)[1].split("(", 1)[0]
                old[name] = node.value.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
    assert M.OLD_FUNCTIONS
    for name, source in M.OLD_FUNCTIONS.items():
        assert normalize(source) == normalize(old[name])


@pytest.mark.parametrize("name", M.RELATIONS)
def test_terminal_sql05_no_generic_finance_exposure(name: str) -> None:
    p = policy_for("sbam", name)
    assert p.classification is Classification.SECURITY_AUTHORITY
    assert p.tenant_locator is None and p.allowed_purposes == frozenset()
    assert exposure_for(name).privileges == {}
