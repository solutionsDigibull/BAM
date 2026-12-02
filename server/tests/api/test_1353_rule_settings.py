"""#1353: Rules workspace settings (RBAC matrix, guardrails, guardrail lists, costing tables)
through the real app (SQLite): defaults until the first save, whole-document replace with
If-Match, validation by the key's contract, audit and tenant isolation."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import test_projects
from sbam_api.audit.models import AuditLog
from sbam_api.masters.models import RuleSettingRow
from sbam_contracts.rules_workspace import SETTING_DEFAULTS, RuleSettingKey
from sqlalchemy import select
from test_auth import problem
from test_masters_api import MastersHarness, engine_with_masters

PATH = "/admin/rule-settings"


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MastersHarness]:
    monkeypatch.setattr(test_projects, "sqlite_engine", engine_with_masters)
    yield MastersHarness(tmp_path)


def default(key: RuleSettingKey) -> dict[str, Any]:
    out: dict[str, Any] = SETTING_DEFAULTS[key].model_dump(mode="json")
    return out


def put(
    h: MastersHarness, key: str, doc: dict[str, Any], if_match: str | None, token: str = ""
) -> Any:
    headers = {"if-match": if_match} if if_match is not None else {}
    return h.call("PUT", f"{PATH}/{key}", token or h.admin_a(), json=doc, headers=headers)


@pytest.mark.parametrize("key", list(RuleSettingKey))
def test_1353_a_key_never_saved_answers_its_defaults_with_etag_0(
    h: MastersHarness, key: RuleSettingKey
) -> None:
    res = h.call("GET", f"{PATH}/{key.value}", h.admin_a())
    assert res.status_code == 200, res.text
    assert res.headers["ETag"] == '"0"'
    assert res.json() == default(key)


def test_1353_an_unknown_key_is_a_404(h: MastersHarness) -> None:
    problem(h.call("GET", f"{PATH}/pricing", h.admin_a()), 404, "NOT_FOUND")
    problem(put(h, "pricing", {}, '"0"'), 404, "NOT_FOUND")


def test_1353_save_replaces_the_document_and_bumps_the_etag(h: MastersHarness) -> None:
    doc = default(RuleSettingKey.RBAC_MATRIX)
    doc["cells"][0][0] = "limited"
    first = put(h, "rbac_matrix", doc, '"0"')
    assert first.status_code == 200, first.text
    assert first.headers["ETag"] == '"1"' and first.json() == doc
    got = h.call("GET", f"{PATH}/rbac_matrix", h.admin_a())
    assert got.json()["cells"][0][0] == "limited" and got.headers["ETag"] == '"1"'
    doc["cells"][0][0] = "no"
    second = put(h, "rbac_matrix", doc, '"1"')
    assert second.status_code == 200 and second.headers["ETag"] == '"2"'


def test_1353_a_write_needs_if_match_and_a_stale_one_conflicts(h: MastersHarness) -> None:
    doc = default(RuleSettingKey.GUARDRAILS)
    problem(put(h, "guardrails", doc, None), 428, "PRECONDITION_REQUIRED")
    problem(put(h, "guardrails", doc, '"3"'), 409, "VERSION_CONFLICT")
    assert put(h, "guardrails", doc, '"0"').status_code == 200
    problem(put(h, "guardrails", doc, '"0"'), 409, "VERSION_CONFLICT")  # the first save won


@pytest.mark.parametrize(
    ("key", "breaks"),
    [
        ("rbac_matrix", lambda d: d["cells"].pop()),  # 7 roles, not 8
        ("rbac_matrix", lambda d: d["cells"][0].__setitem__(0, "maybe")),
        ("guardrails", lambda d: d["items"][0].__setitem__("priority", 101)),
        ("guardrails", lambda d: d["items"][1].__setitem__("id", d["items"][0]["id"])),
        ("guardrails", lambda d: d["items"][0].__setitem__("action", "Delete Prompt")),
        ("costing_tables", lambda d: d.__setitem__("extra", 1)),
    ],
)
def test_1353_a_document_breaking_its_contract_is_a_422(
    h: MastersHarness, key: str, breaks: Any
) -> None:
    doc = default(RuleSettingKey(key))
    breaks(doc)
    res = put(h, key, doc, '"0"')
    body = problem(res, 422, "VALIDATION_ERROR")
    assert all(e["path"].startswith("doc") for e in body["errors"])
    assert h.call("GET", f"{PATH}/{key}", h.admin_a()).headers["ETag"] == '"0"'  # nothing saved


def test_1353_costing_tables_must_stay_rectangular_and_cover_every_area(h: MastersHarness) -> None:
    doc = default(RuleSettingKey.COSTING_TABLES)
    area = next(iter(doc["areas"]))
    doc["areas"][area]["rows"].append(["only one cell"])
    problem(put(h, "costing_tables", doc, '"0"'), 422, "VALIDATION_ERROR")
    doc = default(RuleSettingKey.COSTING_TABLES)
    doc["areas"].pop(area)
    problem(put(h, "costing_tables", doc, '"0"'), 422, "VALIDATION_ERROR")


def test_1353_a_save_is_audited_and_stored_tenant_level(h: MastersHarness) -> None:
    put(h, "guardrail_lists", default(RuleSettingKey.GUARDRAIL_LISTS), '"0"')
    with h.sessions() as s:
        rows = s.scalars(select(RuleSettingRow)).all()
        audits = s.scalars(select(AuditLog).where(AuditLog.action == "RULE_SETTINGS_SAVED")).all()
    assert [(r.key, r.project_id) for r in rows] == [("guardrail_lists", None)]
    assert len(audits) == 1 and audits[0].entity_type == "rule_setting"
    assert audits[0].after == {"key": "guardrail_lists", "row_version": 1}


def test_1353_another_tenant_keeps_its_own_defaults_and_an_fde_is_refused(
    h: MastersHarness,
) -> None:
    doc = default(RuleSettingKey.GUARDRAILS)
    doc["items"] = doc["items"][:1]
    assert put(h, "guardrails", doc, '"0"').status_code == 200
    other = h.call("GET", f"{PATH}/guardrails", h.admin_b())
    assert other.headers["ETag"] == '"0"' and other.json() == default(RuleSettingKey.GUARDRAILS)
    # tenant B's first save is its own row, not a conflict with tenant A's
    assert put(h, "guardrails", doc, '"0"', h.admin_b()).status_code == 200
    assert h.call("GET", f"{PATH}/guardrails", h.realm.token()).status_code in (403, 404)
