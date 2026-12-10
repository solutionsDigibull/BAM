"""Isolated0096 model contract: never register draft models in the main pytest metadata."""

import json
import os
import subprocess
import sys
from typing import Any

import pytest

TARGETS = {
    "financial_verifier_enrollments",
    "financial_terminal_resolutions",
    "financial_resolution_attempts",
    "financial_resolution_effects",
    "financial_resolution_conflicts",
    "financial_resolution_outbox",
}


@pytest.fixture(scope="module")
def draft() -> dict[str, Any]:
    script = """
import importlib,importlib.util,pkgutil,json
import sbam_api
from sbam_api.db.base import Base
from sqlalchemy import create_mock_engine,UniqueConstraint
from sqlalchemy.schema import CreateTable,CreateIndex
for m in pkgutil.iter_modules(sbam_api.__path__):
 if m.ispkg and importlib.util.find_spec(f'sbam_api.{m.name}.models'):
  importlib.import_module(f'sbam_api.{m.name}.models')
before=set(Base.metadata.tables)
import sbam_api.financial_reservations.terminal_models
engine=create_mock_engine('postgresql://',lambda *a,**k:None)
new={}
for key in set(Base.metadata.tables):
 if key.rsplit('.',1)[-1] not in (
  'financial_verifier_enrollments','financial_terminal_resolutions',
  'financial_resolution_attempts','financial_resolution_effects',
  'financial_resolution_conflicts','financial_resolution_outbox'):
  continue
 t=Base.metadata.tables[key]
 new[t.name]={
  'columns':list(t.columns.keys()),'pk':list(t.primary_key.columns.keys()),
  'fks':[(list(f.column_keys),f.referred_table.name,f.ondelete) for f in t.foreign_key_constraints],
  'uniques':[list(u.columns.keys()) for u in t.constraints if isinstance(u,UniqueConstraint)],
  'ddl':str(CreateTable(t).compile(dialect=engine.dialect)),
  'indexes':[str(CreateIndex(i).compile(dialect=engine.dialect)) for i in t.indexes],
 }
print(json.dumps({'before':sorted(before),'new':new}))
"""
    result = subprocess.run(  # noqa: S603 - fixed interpreter/script, no caller input
        [sys.executable, "-c", script],
        env={
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "PYTHONPATH": "api:contracts:workers",
        },
        text=True,
        capture_output=True,
        timeout=15,
        check=True,
    )
    value: dict[str, Any] = json.loads(result.stdout)
    return value


def test_terminal_model01_six_relations_have_exact_global_finance_metadata(
    draft: dict[str, Any],
) -> None:
    assert set(draft["new"]) == TARGETS
    assert all("sbam." + name in draft["before"] for name in TARGETS)
    for table in draft["new"].values():
        assert "tenant_id" not in table["columns"]  # privileged global finance, no wildcard context
        assert table["pk"] and table["fks"]
        assert all(delete == "RESTRICT" for _, _, delete in table["fks"])
        assert "CREATE TABLE sbam." in table["ddl"]


def test_terminal_model02_census_effect_and_operation_identity_keys(draft: dict[str, Any]) -> None:
    tables = draft["new"]
    assert tables["financial_resolution_attempts"]["pk"] == ["resolution_id", "attempt_id"]
    assert ["resolution_id", "ordinal"] in tables["financial_resolution_attempts"]["uniques"]
    assert tables["financial_resolution_effects"]["pk"] == ["resolution_id", "economic_event_id"]
    assert ["reservation_id"] in tables["financial_terminal_resolutions"]["uniques"]
    assert ["budget_id", "operation_id"] in tables["financial_terminal_resolutions"]["uniques"]
    assert ["authority_id", "generation"] == tables["financial_verifier_enrollments"]["pk"]


def test_terminal_model03_zero_retirement_and_outbox_are_explicit_records(
    draft: dict[str, Any],
) -> None:
    tables = draft["new"]
    assert "VERIFIED_ZERO" in tables["financial_terminal_resolutions"]["ddl"]
    assert "retirement_audit_id" in tables["financial_verifier_enrollments"]["columns"]
    assert "WHERE retired_at IS NULL" in "".join(
        tables["financial_verifier_enrollments"]["indexes"]
    )
    assert "FINANCIAL_RESOLUTION_QUARANTINED" in tables["financial_resolution_outbox"]["ddl"]
