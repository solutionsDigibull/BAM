"""#1352: Rules review, duplicates, merge and hygiene through the real app (SQLite).

Date buckets are checked against a fixed day through the service; the HTTP behaviour (auth,
If-Match, tenant isolation) through the routes.
"""

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import test_projects
from sbam_api.masters import rules_hygiene
from test_auth import problem
from test_masters_api import MastersHarness, engine_with_masters

TODAY = date(2026, 12, 2)


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MastersHarness]:
    monkeypatch.setattr(test_projects, "sqlite_engine", engine_with_masters)
    yield MastersHarness(tmp_path)


def rule(h: MastersHarness, rule_id: str, **fields: Any) -> dict[str, Any]:
    payload = {
        "rule_id": rule_id,
        "rule_type_description": f"Rule / Type: Quote / Validation; Description: {rule_id} check",
        "owner_version": "Owner: DigiBull; Version: draft-1",
        "source_evidence": "Quote policy v2",
        "record_status": "Proposed",
        "skill_ref": "SK-01",
        **fields,
    }
    res = h.post("RULES", {"payload": payload})
    assert res.status_code == 201, res.text
    out: dict[str, Any] = res.json()
    return out


def etag_of(h: MastersHarness, entry_id: str) -> str:
    tag: str = h.call("GET", f"/admin/masters/RULES/{entry_id}", h.admin_a()).headers["ETag"]
    return tag


TWIN = "Rule / Type: BOM / Validation; Description: every BOM line needs a part number and price"
TWIN_2 = "Rule / Type: BOM / Validation; Description: each BOM line needs a part number and price"


# --- review ---------------------------------------------------------------------------------------


def test_1352_review_lists_drafts_with_their_near_duplicates_and_checks(h: MastersHarness) -> None:
    rule(h, "RULE-A", rule_type_description=TWIN)
    rule(h, "RULE-B", rule_type_description=TWIN_2, source_evidence="", review_date="2027-01-31")
    rule(h, "RULE-C", rule_type_description="Rule / Type: RBAC / Policy; Description: x")
    res = h.call("GET", "/admin/rules/review", h.admin_a())
    assert res.status_code == 200, res.text
    items = {i["rule"]["stable_id"]: i for i in res.json()["items"]}
    assert set(items) == {"RULE-A", "RULE-B", "RULE-C"}
    assert [d["stable_id"] for d in items["RULE-A"]["duplicates"]] == ["RULE-B"]
    assert items["RULE-A"]["duplicates"][0]["similarity"] >= 0.8
    assert items["RULE-C"]["duplicates"] == []
    assert (items["RULE-A"]["has_source"], items["RULE-A"]["has_review_date"]) == (True, False)
    assert (items["RULE-B"]["has_source"], items["RULE-B"]["has_review_date"]) == (False, True)


def test_1352_an_approved_rule_leaves_the_review_queue(h: MastersHarness) -> None:
    a = rule(h, "RULE-A")
    rule(h, "RULE-B")
    h.call(
        "POST",
        f"/admin/rules/{a['id']}/approve",
        h.admin_a(),
        headers={"if-match": etag_of(h, a["id"])},
    )
    ids = [
        i["rule"]["stable_id"]
        for i in h.call("GET", "/admin/rules/review", h.admin_a()).json()["items"]
    ]
    assert ids == ["RULE-B"]


# --- merge and dismiss ----------------------------------------------------------------------------


def test_1352_merge_retires_the_draft_into_a_live_rule(h: MastersHarness) -> None:
    rule(h, "RULE-A", rule_type_description=TWIN)
    b = rule(h, "RULE-B", rule_type_description=TWIN_2)
    res = h.call(
        "POST",
        f"/admin/rules/{b['id']}/merge",
        h.admin_a(),
        json={"into": "rule-a"},
        headers={"if-match": etag_of(h, b["id"])},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "RETIRED" and body["payload"]["retired_reason"] == "Merged into RULE-A"
    review = h.call("GET", "/admin/rules/review", h.admin_a()).json()["items"]
    assert [i["rule"]["stable_id"] for i in review] == ["RULE-A"] and review[0]["duplicates"] == []


@pytest.mark.parametrize("into", ["RULE-NOPE", "RULE-B"])
def test_1352_merge_needs_another_live_rule(h: MastersHarness, into: str) -> None:
    b = rule(h, "RULE-B")
    res = h.call(
        "POST",
        f"/admin/rules/{b['id']}/merge",
        h.admin_a(),
        json={"into": into},
        headers={"if-match": etag_of(h, b["id"])},
    )
    problem(res, 422, "VALIDATION_ERROR")


def test_1352_only_a_draft_can_be_merged_and_it_needs_if_match(h: MastersHarness) -> None:
    a, b = rule(h, "RULE-A"), rule(h, "RULE-B")
    path = f"/admin/rules/{b['id']}/merge"
    problem(
        h.call("POST", path, h.admin_a(), json={"into": "RULE-A"}), 428, "PRECONDITION_REQUIRED"
    )
    h.call(
        "POST",
        f"/admin/rules/{b['id']}/approve",
        h.admin_a(),
        headers={"if-match": etag_of(h, b["id"])},
    )
    res = h.call(
        "POST",
        path,
        h.admin_a(),
        json={"into": "RULE-A"},
        headers={"if-match": etag_of(h, b["id"])},
    )
    problem(res, 409, "INVALID_TRANSITION")
    assert a["status"] == "PROPOSED"


def test_1352_dismissing_a_pair_hides_it_everywhere(h: MastersHarness) -> None:
    rule(h, "RULE-A", rule_type_description=TWIN)
    rule(h, "RULE-B", rule_type_description=TWIN_2)
    before = h.call("GET", "/admin/rules/hygiene", h.admin_a()).json()["duplicates"]
    assert [(d["a"], d["b"]) for d in before] == [("RULE-A", "RULE-B")]
    res = h.call(
        "POST", "/admin/rules/duplicates/dismiss", h.admin_a(), json={"a": "rule-b", "b": "RULE-A"}
    )
    assert res.status_code == 204, res.text
    assert (
        h.call(
            "POST",
            "/admin/rules/duplicates/dismiss",
            h.admin_a(),
            json={"a": "RULE-A", "b": "RULE-B"},
        ).status_code
        == 204
    )
    assert h.call("GET", "/admin/rules/hygiene", h.admin_a()).json()["duplicates"] == []
    items = h.call("GET", "/admin/rules/review", h.admin_a()).json()["items"]
    assert all(i["duplicates"] == [] for i in items)


def test_1352_dismissing_an_unknown_rule_is_a_404(h: MastersHarness) -> None:
    rule(h, "RULE-A")
    res = h.call(
        "POST", "/admin/rules/duplicates/dismiss", h.admin_a(), json={"a": "RULE-A", "b": "RULE-ZZ"}
    )
    problem(res, 404, "NOT_FOUND")


# --- hygiene and counts (fixed day) ---------------------------------------------------------------


def test_1352_hygiene_buckets_against_a_fixed_day(h: MastersHarness) -> None:
    rule(h, "RULE-OVERDUE", review_date="2026-11-30")
    rule(h, "RULE-SOON", review_date="2026-12-20")
    rule(h, "RULE-LATER", review_date="2027-06-01")
    rule(h, "RULE-UNUSED", skill_ref="")
    rule(h, "RULE-ORPHAN", source_evidence="", owner_version="Version: v1")
    with h.sessions() as s:
        report = rules_hygiene.hygiene(s, h.user(), None, TODAY)
    assert [r.stable_id for r in report.due_for_review] == ["RULE-OVERDUE", "RULE-SOON"]
    assert [r.stable_id for r in report.never_used] == ["RULE-UNUSED"]
    assert [r.stable_id for r in report.no_source_or_owner] == ["RULE-ORPHAN"]


def test_1352_dangling_refs_name_skills_and_orgs_no_master_holds(h: MastersHarness) -> None:
    h.post("SKILLS", {"payload": {"skill_id": "SK-03", "skill": "Costing"}})
    h.post("ORGANIZATION", {"payload": {"org_id": "ORG-BU-01", "company_type": "Unit I"}})
    rule(h, "RULE-OK", skill_ref="SK-3; SK-3.1", mapping_enforcement="Org: ORG-BU-01")
    rule(h, "RULE-BAD", skill_ref="SK-99", mapping_enforcement="Org: ORG-BU-07")
    with h.sessions() as s:
        dangling = rules_hygiene.hygiene(s, h.user(), None, TODAY).dangling
    assert {(d.stable_id, d.kind, d.ref) for d in dangling} == {
        ("RULE-BAD", "skill", "SK-99"),
        ("RULE-BAD", "organization", "ORG-BU-07"),
    }


def test_1352_retired_rules_are_never_hygiene_issues(h: MastersHarness) -> None:
    r = rule(h, "RULE-OLD", review_date="2020-01-01", skill_ref="")
    h.call(
        "POST",
        f"/admin/rules/{r['id']}/reject",
        h.admin_a(),
        json={"reason": "Replaced"},
        headers={"if-match": etag_of(h, r["id"])},
    )
    with h.sessions() as s:
        report = rules_hygiene.hygiene(s, h.user(), None, TODAY)
    assert report.due_for_review == [] and report.never_used == []


def test_1352_counts_feed_the_chips_and_the_badge(h: MastersHarness) -> None:
    a = rule(h, "RULE-A")
    rule(  # never used: the one hygiene issue (worded unlike RULE-A, so no duplicate pair)
        h,
        "RULE-B",
        skill_ref="",
        rule_type_description="Rule / Type: Access / Policy; Description: managers approve quotes",
    )
    h.call(
        "POST",
        f"/admin/rules/{a['id']}/approve",
        h.admin_a(),
        headers={"if-match": etag_of(h, a["id"])},
    )
    res = h.call("GET", "/admin/rules/counts", h.admin_a())
    assert res.status_code == 200, res.text
    assert res.json() == {"draft": 1, "active": 1, "retired": 0, "hygiene_issues": 1}


# --- isolation ------------------------------------------------------------------------------------


def test_1352_another_tenant_sees_nothing_and_an_fde_is_refused(h: MastersHarness) -> None:
    b = rule(h, "RULE-B")
    rule(h, "RULE-A")
    assert h.call("GET", "/admin/rules/review", h.admin_b()).json()["items"] == []
    assert h.call("GET", "/admin/rules/counts", h.admin_b()).json()["draft"] == 0
    merge = h.call(
        "POST",
        f"/admin/rules/{b['id']}/merge",
        h.admin_b(),
        json={"into": "RULE-A"},
        headers={"if-match": etag_of(h, b["id"])},
    )
    problem(merge, 404, "NOT_FOUND")
    dismiss = h.call(
        "POST", "/admin/rules/duplicates/dismiss", h.admin_b(), json={"a": "RULE-A", "b": "RULE-B"}
    )
    problem(dismiss, 404, "NOT_FOUND")
    assert h.call("GET", "/admin/rules/hygiene", h.realm.token()).status_code in (403, 404)
