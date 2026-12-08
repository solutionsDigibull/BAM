"""#1467 (DIG-31, DIG-9): a rule cannot be created empty or saved without its description.

Rule / Type / Description is required on create and on a new version (422 on its field, nothing
written). Approve and reject do not check it, so a rule saved empty before the check can be retired.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
import test_projects
from test_1351_rules_lifecycle import DRAFT, etag_of, reject, rule
from test_auth import problem
from test_masters_api import MastersHarness, engine_with_masters

FIELD = "payload.rule_type_description"


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MastersHarness]:
    monkeypatch.setattr(test_projects, "sqlite_engine", engine_with_masters)
    yield MastersHarness(tmp_path)


def rule_count(h: MastersHarness) -> int:
    res = h.call("GET", "/admin/masters/RULES?limit=200", h.admin_a())
    assert res.status_code == 200, res.text
    return len(res.json()["items"])


def field_errors(body: dict[str, object]) -> dict[str, str]:
    errors = body.get("errors") or []
    assert isinstance(errors, list)
    return {e["path"]: e["message"] for e in errors}


@pytest.mark.parametrize("payload", [{}, {"rule_type_description": "   \n\t "}])
def test_1467_t01_an_empty_rule_is_refused_and_nothing_is_created(
    h: MastersHarness, payload: dict[str, str]
) -> None:
    before = rule_count(h)
    res = h.post("RULES", {"payload": payload})
    assert res.status_code == 422, res.text
    assert (
        field_errors(problem(res, 422, "VALIDATION_ERROR"))[FIELD]
        == "Rule / Type / Description is required"
    )
    assert rule_count(h) == before


def test_1467_t02_a_new_version_cannot_blank_the_description(h: MastersHarness) -> None:
    r = rule(h)
    res = h.call(
        "POST",
        f"/admin/masters/RULES/{r['id']}/versions",
        h.admin_a(),
        json={"payload": {**DRAFT, "rule_type_description": "  "}},
        headers={"if-match": etag_of(h, r["id"])},
    )
    assert res.status_code == 422, res.text
    assert FIELD in field_errors(problem(res, 422, "VALIDATION_ERROR"))
    got = h.call("GET", f"/admin/masters/RULES/{r['id']}", h.admin_a()).json()
    assert got["version"] == 1
    assert got["payload"]["rule_type_description"] == DRAFT["rule_type_description"]


def test_1467_t03_a_rule_with_a_description_gets_a_server_id(h: MastersHarness) -> None:
    r = rule(h, {"rule_type_description": "Policy: every quote names its currency"})
    assert r["row_label"].startswith("RULE-CUSTOM-")


def test_1467_a_rule_saved_empty_before_the_check_can_still_be_retired(
    h: MastersHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sbam_api.masters import service

    monkeypatch.setattr(service, "REQUIRED", {})  # as before #1467
    r = rule(h, {})
    monkeypatch.undo()
    res = reject(h, r["id"], "Created empty by mistake (DIG-31)", etag_of(h, r["id"]))
    assert res.status_code == 200, res.text
