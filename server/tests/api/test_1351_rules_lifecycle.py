"""#1351: the Rules workspace lifecycle through the real app and auth chain (SQLite).

Draft -> Active (approve), Draft/Active -> Retired with a reason (reject), the version history,
the Rules list with its derived fields, and only Active rules reaching the masters context
(decision on #1356).
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import test_projects
from sbam_api.audit.models import AuditLog
from sbam_api.masters import service
from sbam_api.storage.local import LocalDiskBackend
from sqlalchemy import select
from test_auth import problem
from test_masters_api import MastersHarness, engine_with_masters

DRAFT = {
    "rule_id": "RULE-QUOTE-01",
    "rule_type_description": "Rule / Type: Quote / Validation; Description: every line has a price",
    "owner_version": "Owner: DigiBull; Version: draft-1",
    "record_status": "Proposed",
    "skill_ref": "SK-01; SK-3.1",
    "review_date": "2026-01-01",
}


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MastersHarness]:
    monkeypatch.setattr(test_projects, "sqlite_engine", engine_with_masters)
    yield MastersHarness(tmp_path)


def rule(h: MastersHarness, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    res = h.post("RULES", {"payload": payload or DRAFT})
    assert res.status_code == 201, res.text
    out: dict[str, Any] = res.json()
    return out


def etag_of(h: MastersHarness, entry_id: str) -> str:
    res = h.call("GET", f"/admin/masters/RULES/{entry_id}", h.admin_a())
    assert res.status_code == 200, res.text
    tag: str = res.headers["ETag"]
    return tag


def approve(h: MastersHarness, entry_id: str, tag: str | None, token: str | None = None) -> Any:
    headers = {"if-match": tag} if tag else {}
    return h.call("POST", f"/admin/rules/{entry_id}/approve", token or h.admin_a(), headers=headers)


def reject(h: MastersHarness, entry_id: str, reason: str, tag: str | None) -> Any:
    headers = {"if-match": tag} if tag else {}
    return h.call(
        "POST",
        f"/admin/rules/{entry_id}/reject",
        h.admin_a(),
        json={"reason": reason},
        headers=headers,
    )


def audit_actions(h: MastersHarness) -> list[str]:
    with h.sessions() as s:
        return [a.action for a in s.scalars(select(AuditLog))]


# --- approve / reject


def test_1351_approve_makes_a_draft_active_as_a_new_version(h: MastersHarness) -> None:
    r = rule(h)
    res = approve(h, r["id"], etag_of(h, r["id"]))
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["status"], body["version"]) == ("APPROVED", 2)
    assert body["payload"]["record_status"] == "Active"
    assert body["payload"]["owner_version"] == "Owner: DigiBull; Version: draft-2"
    assert res.headers["ETag"] != ""
    assert "RULE_APPROVED" in audit_actions(h)


def test_1351_reject_retires_with_the_reason_kept(h: MastersHarness) -> None:
    r = rule(h)
    res = reject(h, r["id"], "Duplicate of RULE-QUOTE-00", etag_of(h, r["id"]))
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "RETIRED" and body["version"] == 2
    assert body["payload"]["record_status"] == "Retired"
    assert body["payload"]["retired_reason"] == "Duplicate of RULE-QUOTE-00"
    assert "RULE_REJECTED" in audit_actions(h)


def test_1351_an_active_rule_can_be_rejected_but_not_approved_again(h: MastersHarness) -> None:
    r = rule(h)
    assert approve(h, r["id"], etag_of(h, r["id"])).status_code == 200
    problem(approve(h, r["id"], etag_of(h, r["id"])), 409, "INVALID_TRANSITION")
    assert reject(h, r["id"], "Superseded", etag_of(h, r["id"])).status_code == 200


def test_1351_a_retired_rule_is_final(h: MastersHarness) -> None:
    r = rule(h)
    assert reject(h, r["id"], "Not needed", etag_of(h, r["id"])).status_code == 200
    problem(approve(h, r["id"], etag_of(h, r["id"])), 409, "INVALID_TRANSITION")
    problem(reject(h, r["id"], "again", etag_of(h, r["id"])), 409, "INVALID_TRANSITION")


def test_1351_a_reject_needs_a_reason(h: MastersHarness) -> None:
    r = rule(h)
    for reason in ("", "   "):
        assert reject(h, r["id"], reason, etag_of(h, r["id"])).status_code == 422
    with h.sessions() as s:
        assert "RULE_REJECTED" not in [a.action for a in s.scalars(select(AuditLog))]


def test_1351_writes_need_a_current_if_match(h: MastersHarness) -> None:
    r = rule(h)
    problem(approve(h, r["id"], None), 428, "PRECONDITION_REQUIRED")
    stale = etag_of(h, r["id"])
    assert approve(h, r["id"], stale).status_code == 200
    problem(reject(h, r["id"], "late", stale), 409, "VERSION_CONFLICT")


def test_1351_only_rules_have_a_lifecycle(h: MastersHarness) -> None:
    tool = h.post("TOOLING", {"payload": {"tooling_id": "TOOL-1", "tool_name": "x"}}).json()
    problem(approve(h, tool["id"], '"0"'), 404, "NOT_FOUND")


def test_1351_another_tenant_or_an_fde_never_reaches_a_rule(h: MastersHarness) -> None:
    r = rule(h)
    tag = etag_of(h, r["id"])
    problem(approve(h, r["id"], tag, h.admin_b()), 404, "NOT_FOUND")
    problem(h.call("GET", f"/admin/rules/{r['id']}/history", h.admin_b()), 404, "NOT_FOUND")
    assert h.call("GET", "/admin/rules", h.admin_b()).json()["items"] == []
    assert approve(h, r["id"], tag, h.realm.token()).status_code in (403, 404)
    assert approve(h, r["id"], tag).status_code == 200  # the owner's ETag still holds


# --- history and the Rules list


def test_1351_history_lists_every_version_newest_first(h: MastersHarness) -> None:
    r = rule(h)
    approve(h, r["id"], etag_of(h, r["id"]))
    reject(h, r["id"], "Replaced by RULE-QUOTE-02", etag_of(h, r["id"]))
    res = h.call("GET", f"/admin/rules/{r['id']}/history", h.admin_a())
    assert res.status_code == 200, res.text
    entries = res.json()["entries"]
    assert [(e["version"], e["lifecycle"]) for e in entries] == [
        (3, "Retired"),
        (2, "Active"),
        (1, "Draft"),
    ]
    assert entries[0]["note"] == "Replaced by RULE-QUOTE-02" and entries[0]["by"]


def test_1351_the_rules_list_carries_the_derived_fields_and_filters(h: MastersHarness) -> None:
    draft, active = rule(h), rule(h, {**DRAFT, "rule_id": "RULE-QUOTE-02"})
    approve(h, active["id"], etag_of(h, active["id"]))
    rows = h.call("GET", "/admin/rules", h.admin_a()).json()["items"]
    by_id = {row["stable_id"]: row for row in rows}
    first = by_id["RULE-QUOTE-01"]
    assert first["entry_id"] == draft["id"] and first["version"] == 1
    assert (first["family"], first["category"], first["lifecycle"]) == (
        "Validation",
        "Quote",
        "Draft",
    )
    assert (first["owner"], first["version_label"]) == ("DigiBull", "draft-1")
    assert first["used_by"] == ["SK-01", "SK-3.1"]
    assert first["review_state"] == "overdue" and first["review_days"] < 0
    assert [
        r["stable_id"]
        for r in h.call("GET", "/admin/rules?status=draft", h.admin_a()).json()["items"]
    ] == ["RULE-QUOTE-01"]
    assert [
        r["stable_id"]
        for r in h.call("GET", "/admin/rules?status=active", h.admin_a()).json()["items"]
    ] == ["RULE-QUOTE-02"]
    assert h.call("GET", "/admin/rules?status=bogus", h.admin_a()).status_code == 422


# --- only Active rules reach the pipeline (#1356)


def test_1351_only_active_rules_go_into_the_masters_context(
    h: MastersHarness, tmp_path: Path
) -> None:
    project = h.create("EMS RFQ costing")
    draft = rule(h)
    active = rule(h, {**DRAFT, "rule_id": "RULE-QUOTE-02"})
    approve(h, active["id"], etag_of(h, active["id"]))
    with h.sessions() as s:
        snap = service.create_snapshot(s, h.user(), uuid.UUID(project["id"]))
        report = service.export_master_context(
            s,
            h.user(),
            snap.id,
            uuid.UUID(project["id"]),
            LocalDiskBackend(tmp_path / "store"),
            datetime(2026, 12, 2, tzinfo=UTC),
        )
    assert "RULE-QUOTE-02" in " ".join(report.included)
    excluded = {e.stable_id: e.reason for e in report.excluded}
    assert excluded.get(draft["stable_id"]) == "DRAFT_RULE"


@pytest.mark.parametrize("bogus", ["not-a-uuid"])
def test_1351_a_malformed_rule_id_is_a_422(h: MastersHarness, bogus: str) -> None:
    assert h.call("POST", f"/admin/rules/{bogus}/approve", h.admin_a()).status_code == 422
