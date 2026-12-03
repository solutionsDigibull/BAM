"""#1355: Load BuLLM samples through the real app (SQLite): the reference rows land once per
tenant, rules as drafts, a second load writes nothing, and other tenants are untouched."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import test_projects
from sbam_api.audit.models import AuditLog
from sbam_api.masters.samples import ORDER, sample_rows
from sbam_contracts.masters import MasterType
from sqlalchemy import select
from test_masters_api import MastersHarness, engine_with_masters

EXPECTED = {"ORGANIZATION": 3, "SKILLS": 8, "AGENTS": 8, "TOOLING": 173, "RULES": 41}


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MastersHarness]:
    monkeypatch.setattr(test_projects, "sqlite_engine", engine_with_masters)
    yield MastersHarness(tmp_path)


def load(h: MastersHarness, token: str) -> dict[str, Any]:
    res = h.call("POST", "/admin/masters/samples", token)
    assert res.status_code == 200, res.text
    out: dict[str, Any] = res.json()
    return out


def by_type(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["master_type"]: r for r in report["reports"]}


def test_1355_the_packaged_samples_are_the_reference_workbook() -> None:
    rows = sample_rows()
    assert {mt.value: len(rows[mt]) for mt in ORDER} == EXPECTED
    assert all(r["record_status"].startswith("Proposed") for r in rows[MasterType.RULES])
    # the workbook repeats three tool ids; the repeats load under fixed "-2" ids
    assert sum(r["tooling_id"].endswith("-2") for r in rows[MasterType.TOOLING]) == 3


def test_1355_a_load_creates_every_sample_and_rules_arrive_as_drafts(h: MastersHarness) -> None:
    report = by_type(load(h, h.admin_a()))
    assert {k: len(r["created"]) for k, r in report.items()} == EXPECTED
    assert all(r["errors"] == [] and r["conflicts"] == [] for r in report.values())
    counts = h.call("GET", "/admin/rules/counts", h.admin_a()).json()
    assert (counts["draft"], counts["active"]) == (41, 0)
    tools = h.call("GET", "/admin/masters/TOOLING?limit=500", h.admin_a()).json()["items"]
    assert len(tools) == 173


def test_1355_twice_in_a_row_loads_once(h: MastersHarness) -> None:
    load(h, h.admin_a())
    again = by_type(load(h, h.admin_a()))
    assert all(r["created"] == [] for r in again.values())
    assert {k: r["skipped_exact"] for k, r in again.items()} == EXPECTED
    with h.sessions() as s:
        audits = s.scalars(select(AuditLog).where(AuditLog.action == "MASTER_SAMPLES_LOADED")).all()
    assert [a.after for a in audits] == [EXPECTED, {k: 0 for k in EXPECTED}]


def test_1355_an_edited_row_is_never_overwritten(h: MastersHarness) -> None:
    load(h, h.admin_a())
    org = h.call("GET", "/admin/masters/ORGANIZATION", h.admin_a()).json()["items"][0]
    etag = h.call("GET", f"/admin/masters/ORGANIZATION/{org['id']}", h.admin_a()).headers["ETag"]
    payload = {**org["payload"], "location": "Mysuru"}
    edit = h.call(
        "POST",
        f"/admin/masters/ORGANIZATION/{org['id']}/versions",
        h.admin_a(),
        json={"payload": payload},
        headers={"if-match": etag},
    )
    assert edit.status_code == 201, edit.text
    again = by_type(load(h, h.admin_a()))["ORGANIZATION"]
    assert [c["stable_id"] for c in again["conflicts"]] == [org["stable_id"]]
    kept = h.call("GET", f"/admin/masters/ORGANIZATION/{org['id']}", h.admin_a()).json()
    assert kept["payload"]["location"] == "Mysuru"


def test_1355_each_tenant_loads_its_own_and_an_fde_is_refused(h: MastersHarness) -> None:
    load(h, h.admin_a())
    assert h.call("GET", "/admin/rules/counts", h.admin_b()).json()["draft"] == 0
    report = by_type(load(h, h.admin_b()))
    assert len(report["RULES"]["created"]) == 41  # tenant A's rows don't block tenant B
    assert h.call("POST", "/admin/masters/samples", h.realm.token()).status_code in (403, 404)
