"""Revert a scope change through the real app and auth chain: `POST P/sow/revert`.

The FDE started a scope change from the approved v1 (`POST P/sow/new-version`) and now drops the
draft: the project returns to WORKFLOW_CREATED, the approved version is current again, and the open
drafts stay in the history as SUPERSEDED. Reuses the new-version harness (the MS01.1 SOW, v1's
Workflow with three Sub-Skills).
"""

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sbam_api.audit.models import AuditLog
from sbam_api.core.ids import uuid7
from sbam_api.isatvon.models import SubSkill
from sbam_api.temporal.models import TemporalRun
from sbam_contracts.api import API_BASE
from sbam_contracts.sow_api import SOW_REGENERATE
from sqlalchemy import select
from test_auth import TENANT_A, TENANT_B, problem
from test_sow_new_version_api import Harness as ScopeHarness

REASON = "Not this time"


class Harness(ScopeHarness):
    def revert(self, reason: Any = REASON, token: str | None = None) -> Any:
        body = {} if reason is None else {"reason": reason}
        return self.call(
            "POST", f"/projects/{self.project}/sow/revert", token or self.fde(), json=body
        )

    def states(self) -> dict[int, str]:
        return {number: self.version_row(number).state for number in self.numbers()}

    def numbers(self) -> list[int]:
        return [v["version"] for v in self.get("/versions").json()["items"]]

    def add_run(self, state: str, kind: str = SOW_REGENERATE) -> None:
        with self.sessions() as s:
            row = TemporalRun(
                id=uuid7(),
                tenant_id=TENANT_A,
                project_id=uuid.UUID(self.project),
                temporal_workflow_id=f"sow-{self.project}",
                temporal_run_id=uuid.uuid4().hex,
                type=kind,
                task_queue="sbam-llm",
                subject_type="project",
                subject_id=uuid.UUID(self.project),
                state=state,
                current_stage="sow",
            )
            s.add(row)
            s.commit()


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def test_sow_revert_t01_the_draft_is_dropped_and_the_approved_version_is_current(
    h: Harness,
) -> None:
    h.approved_v1()
    assert h.new_version().status_code == 201
    assert h.project_state() == "SOW_REVIEW"
    res = h.revert()
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["version"], body["status"]) == (1, "APPROVED")
    assert res.headers["ETag"] == h.get("").json()["etag"]  # what the editor saves against
    overview = h.get("").json()
    assert overview["current"]["version"] == 1
    assert h.project_state() == "WORKFLOW_CREATED"
    # the draft stays in the history, superseded; the approved version is untouched
    assert h.states() == {1: "APPROVED", 2: "SUPERSEDED"}
    with h.sessions() as s:
        audit = s.scalars(select(AuditLog).where(AuditLog.action == "SOW_REVERTED")).one()
    assert audit.before == {"dropped_versions": [2]}
    assert audit.after == {"version": 1, "reason": REASON}


def test_sow_revert_t02_every_open_draft_is_dropped_not_only_the_last(h: Harness) -> None:
    h.approved_v1()
    h.new_version()
    h.save_doc(h.doc(features__0__name="Investor OTP & refunds"))  # v3
    h.save_doc(h.doc(features__0__name="Investor OTP & refunds, again"))  # v4
    assert h.revert().status_code == 200
    assert h.states() == {1: "APPROVED", 2: "SUPERSEDED", 3: "SUPERSEDED", 4: "SUPERSEDED"}
    assert h.get("").json()["current"]["version"] == 1


def test_sow_revert_t03_the_reason_is_optional(h: Harness) -> None:
    h.approved_v1()
    h.new_version()
    assert h.revert(reason=None).status_code == 200
    with h.sessions() as s:
        audit = s.scalars(select(AuditLog).where(AuditLog.action == "SOW_REVERTED")).one()
    assert audit.after == {"version": 1, "reason": None}


@pytest.mark.parametrize("reason", ["", "x" * 501])
def test_sow_revert_t04_a_given_reason_is_bounded(h: Harness, reason: str) -> None:
    h.approved_v1()
    h.new_version()
    body = problem(h.revert(reason), 422, "VALIDATION_ERROR")
    assert any(e["path"].endswith("reason") for e in body["errors"])
    assert h.project_state() == "SOW_REVIEW"  # nothing was changed


def test_sow_revert_t05_without_an_approved_version_it_is_409(h: Harness) -> None:
    problem(h.revert(), 409, "NO_APPROVED_SOW")


def test_sow_revert_t06_with_no_open_draft_it_is_409_and_changes_nothing(h: Harness) -> None:
    h.approved_v1()
    problem(h.revert(), 409, "NOT_IN_REVIEW")
    assert h.project_state() == "WORKFLOW_CREATED"
    assert h.states() == {1: "APPROVED"}


def test_sow_revert_t07_a_second_revert_is_409(h: Harness) -> None:
    h.approved_v1()
    h.new_version()
    assert h.revert().status_code == 200
    problem(h.revert(), 409, "NOT_IN_REVIEW")


def test_sow_revert_t08_a_running_generation_refuses(h: Harness) -> None:
    h.approved_v1()
    h.new_version()
    h.add_run("RUNNING")
    problem(h.revert(), 409, "SOW_GENERATING")
    assert h.project_state() == "SOW_REVIEW"
    assert h.states() == {1: "APPROVED", 2: "IN_REVIEW"}


def test_sow_revert_t09_a_finished_or_other_run_does_not_block_it(h: Harness) -> None:
    h.approved_v1()
    h.new_version()
    h.add_run("FAILED")  # a failed regeneration (e.g. BudgetExceeded) must not trap the project
    assert h.revert().status_code == 200


def test_sow_revert_t10_the_project_state_must_be_review(h: Harness) -> None:
    h.approved_v1()
    h.new_version()
    h.set_project_state("SOW_GENERATING")
    problem(h.revert(), 409, "SOW_GENERATING")
    h.set_project_state("SOW_GENERATION_FAILED")
    problem(h.revert(), 409, "NOT_IN_REVIEW")


def test_sow_revert_t11_the_workflow_and_its_sub_skills_are_untouched(h: Harness) -> None:
    wf = h.approved_v1()
    h.new_version()
    with h.sessions() as s:
        before = {r.skill_id: r.state for r in s.scalars(select(SubSkill)).all()}
    assert h.revert().status_code == 200
    with h.sessions() as s:
        after = {r.skill_id: r.state for r in s.scalars(select(SubSkill)).all()}
    assert before == after and len(after) == 3
    assert h.get("").json()["current"]["version"] == 1
    assert wf is not None


def test_sow_revert_t12_a_new_scope_change_works_after_a_revert(h: Harness) -> None:
    h.approved_v1()
    h.new_version()
    assert h.revert().status_code == 200
    res = h.new_version()
    assert res.status_code == 201, res.text
    assert res.json()["version"] == 3  # numbers keep counting; the dropped v2 stays in history
    assert h.project_state() == "SOW_REVIEW"


def test_sow_revert_t13_another_tenant_gets_404(h: Harness) -> None:
    h.approved_v1()
    h.new_version()
    other = h.realm.token(uuid.uuid4(), tenant_id=[str(TENANT_B)])
    problem(h.revert(token=other), 404, "NOT_FOUND")
    assert h.project_state() == "SOW_REVIEW"


def test_sow_revert_t14_it_needs_a_signed_in_fde(h: Harness) -> None:
    h.approved_v1()
    h.new_version()
    res = h.client.post(f"{API_BASE}/projects/{h.project}/sow/revert", json={})  # no token at all
    assert res.status_code == 401
    assert h.project_state() == "SOW_REVIEW"
