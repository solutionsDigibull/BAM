"""E12.6b Build & Test dashboard API: `GET W/builds` and `GET W/sub-skills/{id}/gates`, over rows
the build wrote. The shapes are the committed `build_dashboard` contract, which the responses are
parsed with here, so a drift between what the client reads and what is served fails this test."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from sbam_api.core.ids import uuid7
from sbam_api.db.repository import TenantContext
from sbam_api.isatvon.models import SubSkill
from sbam_api.manifests.models import GateResultRow
from sbam_api.temporal.models import TemporalRun
from sbam_api.temporal.repository import TemporalRunRepository
from sbam_api.testruns.models import TestRunRow
from sbam_contracts.build_dashboard import BuildRow, BuildsResponse, GateName, GatesResponse
from sbam_contracts.promptfoo import LoopTestsBadge, TestRunState
from sqlalchemy import event
from test_auth import FDE_A2, TENANT_A, TENANT_B, problem
from test_code_view_api import Harness as CodeHarness


class Harness(CodeHarness):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        for table in (GateResultRow.__table__, TemporalRun.__table__, TestRunRow.__table__):
            table.create(self.sessions.kw["bind"], checkfirst=True)  # type: ignore[attr-defined]

    def put_state(self, state: str, sub: uuid.UUID | None = None) -> None:
        with self.sessions() as s:
            row = s.get(SubSkill, sub or self.sub)
            assert row is not None
            row.state = state
            s.commit()

    def put_gate(
        self,
        gate: str,
        status: str,
        *,
        build_no: int = 1,
        cycle: int = 0,
        attempt: int = 0,
        findings: list[dict[str, Any]] | None = None,
        sub: uuid.UUID | None = None,
    ) -> None:
        with self.sessions() as s:
            s.add(
                GateResultRow(
                    id=uuid7(),
                    tenant_id=TENANT_A,
                    project_id=uuid.UUID(self.project),
                    sub_skill_id=sub or self.sub,
                    gate=gate,
                    status=status,
                    findings=findings or [],
                    tool_version="1.0",
                    build_no=build_no,
                    cycle=cycle,
                    attempt=attempt,
                )
            )
            s.commit()

    def put_stage(self, stage: str) -> None:
        with self.sessions() as s:
            s.add(
                TemporalRun(
                    id=uuid7(),
                    tenant_id=TENANT_A,
                    project_id=uuid.UUID(self.project),
                    temporal_workflow_id="sub-skill-build",
                    temporal_run_id="r1",
                    type="SubSkillBuild",
                    task_queue="build",
                    subject_type="sub_skill",
                    subject_id=self.sub,
                    state="RUNNING",
                    current_stage=stage,
                )
            )
            s.commit()

    def put_run(
        self,
        state: str = "PASS",
        passed: int = 3,
        total: int = 3,
        *,
        sub: uuid.UUID | None = None,
        tenant: uuid.UUID = TENANT_A,
    ) -> None:
        """A `test_runs` row as the run stage writes it (UUIDv7 ids: a later call is newer)."""
        with self.sessions() as s:
            s.add(
                TestRunRow(
                    id=uuid7(),
                    tenant_id=tenant,
                    project_id=uuid.UUID(self.project),
                    sub_skill_id=sub or self.sub,
                    code_attempt_id=uuid7(),
                    sandbox_run_id=uuid7(),
                    suite_sha256="a" * 64,
                    state=state,
                    total=total,
                    passed=passed,
                    failed=total - passed,
                    non_certifying=state == "NON_CERTIFYING",
                    results=[],
                    created_by="test",
                )
            )
            s.commit()

    def grid(self) -> dict[uuid.UUID, BuildRow]:
        body = BuildsResponse.model_validate(self.builds().json())
        return {row.sub_skill_id: row for row in body.sub_skills}

    @contextmanager
    def statements(self) -> Iterator[list[str]]:
        """Every SQL statement the app sends to the database inside the block."""
        seen: list[str] = []
        engine = self.sessions.kw["bind"]

        def record(*args: Any) -> None:
            seen.append(args[2])  # (conn, cursor, statement, parameters, context, executemany)

        event.listen(engine, "before_cursor_execute", record)
        try:
            yield seen
        finally:
            event.remove(engine, "before_cursor_execute", record)

    def builds(self, token: str | None = None, workflow: uuid.UUID | None = None) -> Any:
        return self.call(
            "GET", f"{self.path(workflow or self.workflow_id)}/builds", token or self.fde()
        )

    def gates(self, query: str = "", token: str | None = None, sub: uuid.UUID | None = None) -> Any:
        url = f"{self.path(self.workflow_id)}/sub-skills/{sub or self.sub}/gates{query}"
        return self.call("GET", url, token or self.fde())


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    return Harness(tmp_path)


def test_e12_6b_t01_a_sub_skill_without_results_shows_no_gate_and_is_not_active(h: Harness) -> None:
    body = BuildsResponse.model_validate(h.builds().json())
    [row] = body.sub_skills
    assert (row.sub_skill_id, row.state.value, row.attempt, row.gates) == (h.sub, "VALID", 0, {})
    assert row.stage.value == "build_manifest" and body.active is False
    assert body.workflow_id == h.workflow_id


def test_e12_6b_t02_the_newest_attempt_of_the_newest_build_is_the_row(h: Harness) -> None:
    h.put_gate("AST_SYNTAX", "FAILED", attempt=0)
    h.put_gate("AST_SYNTAX", "PASSED", attempt=1)
    h.put_gate("RUFF", "PASSED", attempt=1)
    h.put_gate("AST_SYNTAX", "PASSED", build_no=1, cycle=0, attempt=2)
    h.put_gate(
        "AST_SYNTAX", "FAILED", build_no=2, cycle=0, attempt=0
    )  # a newer build wins over all
    [row] = BuildsResponse.model_validate(h.builds().json()).sub_skills
    assert row.attempt == 0
    assert {g.value: s.value for g, s in row.gates.items()} == {"AST_SYNTAX": "FAILED"}


def test_e12_6b_t03_a_retry_cycle_replaces_the_failed_one(h: Harness) -> None:
    h.put_gate("MYPY", "FAILED", cycle=0, attempt=2)
    h.put_gate("MYPY", "PASSED", cycle=1, attempt=0)
    [row] = BuildsResponse.model_validate(h.builds().json()).sub_skills
    assert (row.attempt, row.gates[GateName.MYPY].value) == (0, "PASSED")


def test_e12_6b_t04_a_building_sub_skill_is_active_and_its_stage_gate_runs(h: Harness) -> None:
    h.put_state("BUILDING")
    h.put_stage("check_libraries")
    body = BuildsResponse.model_validate(h.builds().json())
    assert body.active is True
    assert body.sub_skills[0].stage.value == "check_libraries"
    assert body.sub_skills[0].gates[GateName.LIBRARIES].value == "RUNNING"


@pytest.mark.parametrize(
    ("state", "stage"),
    [("CERTIFIED", "done"), ("FROZEN", "done"), ("NEEDS_FDE_REVIEW", "wait_retry")],
)
def test_e12_6b_t05_a_finished_or_waiting_sub_skill_is_not_active(
    h: Harness, state: str, stage: str
) -> None:
    h.put_state(state)
    h.put_stage("ast_gate")  # a stale mirror never overrides the Sub-Skill's own state
    body = BuildsResponse.model_validate(h.builds().json())
    assert body.active is False and body.sub_skills[0].stage.value == stage


def test_e12_6b_t06_gates_come_in_order_with_pending_for_the_ones_not_run(h: Harness) -> None:
    finding = {"gate": "RUFF", "code": "F401", "message": "unused", "file": "a.py", "line": 3}
    h.put_gate("RUFF", "FAILED", findings=[finding, {"message": "old shape", "extra": 1}])
    body = GatesResponse.model_validate(h.gates().json())
    assert [g.gate for g in body.gates] == list(GateName)
    ruff = next(g for g in body.gates if g.gate == GateName.RUFF)
    assert ruff.status.value == "FAILED" and ruff.tool_version == "1.0"
    assert [(f.code, f.line) for f in ruff.findings] == [("F401", 3), ("UNKNOWN", None)]
    assert {g.status.value for g in body.gates if g.gate != GateName.RUFF} == {"PENDING"}
    assert body.attempt == 0


def test_e12_6b_t07_the_attempt_query_picks_an_attempt_and_defaults_to_the_newest(
    h: Harness,
) -> None:
    h.put_gate("BLACK", "FAILED", attempt=0)
    h.put_gate("BLACK", "PASSED", attempt=1)
    newest = GatesResponse.model_validate(h.gates().json())
    first = GatesResponse.model_validate(h.gates("?attempt=0").json())
    assert newest.attempt == 1 and first.attempt == 0
    assert [
        next(g for g in r.gates if g.gate == GateName.BLACK).status.value for r in (newest, first)
    ] == ["PASSED", "FAILED"]
    assert h.gates("?attempt=3").status_code == 422
    assert h.gates("?attempt=-1").status_code == 422


def test_e12_6b_t08_no_results_at_all_is_every_gate_pending_not_an_error(h: Harness) -> None:
    body = GatesResponse.model_validate(h.gates().json())
    assert len(body.gates) == len(GateName) and body.attempt == 0
    assert {g.status.value for g in body.gates} == {"PENDING"}


def test_e12_6b_t09_other_tenants_unassigned_fdes_and_invented_ids_get_404(h: Harness) -> None:
    h.put_gate("RUFF", "PASSED")
    other = h.realm.token(uuid.uuid4(), tenant_id=[str(TENANT_B)])
    unassigned = h.realm.token(FDE_A2)
    for token in (other, unassigned):
        problem(h.builds(token), 404, "NOT_FOUND")
        problem(h.gates(token=token), 404, "NOT_FOUND")
    problem(h.builds(workflow=uuid7()), 404, "NOT_FOUND")
    problem(h.gates(sub=uuid7()), 404, "NOT_FOUND")


def test_e12_6b_t10_a_sub_skill_of_another_workflow_or_tenant_is_404(h: Harness) -> None:
    other_workflow = h.workflow(2, sow_version=h.generated(h.structured))
    foreign = h.sub_skill(other_workflow)
    h.put_gate("RUFF", "PASSED", sub=foreign)
    problem(h.gates(sub=foreign), 404, "NOT_FOUND")
    elsewhere = h.sub_skill(h.workflow_id, tenant=TENANT_B)
    problem(h.gates(sub=elsewhere), 404, "NOT_FOUND")
    other_rows = BuildsResponse.model_validate(h.builds().json()).sub_skills
    assert [r.sub_skill_id for r in other_rows] == [h.sub]  # neither foreign one is listed


def test_e12_6b_t11_a_workflow_of_another_project_is_404(h: Harness) -> None:
    from sbam_api.workflows.models import Workflow

    stranger = h.workflow(2, sow_version=h.generated(h.structured))
    with h.sessions() as s:
        row = s.get(Workflow, stranger)
        assert row is not None
        row.project_id = uuid.uuid4()
        s.commit()
    problem(h.builds(workflow=stranger), 404, "NOT_FOUND")


def test_e12_6b_t12_without_a_token_it_is_401(h: Harness) -> None:
    url = f"{h.path(h.workflow_id)}/builds"
    res = h.client.get(f"/api/v1{url}" if not url.startswith("/api") else url)
    assert res.status_code == 401


def _badge(state: TestRunState, passed: int, total: int) -> LoopTestsBadge:
    return LoopTestsBadge(state=state, passed=passed, total=total)


def test_e13_6_t02_grid_shows_the_loop_tests_badge(h: Harness) -> None:
    h.put_run("PASS", 3, 3)
    assert h.grid()[h.sub].loop_tests == _badge(TestRunState.PASS, 3, 3)
    assert h.builds().json()["sub_skills"][0]["loop_tests"] == {
        "state": "PASS",
        "passed": 3,
        "total": 3,
    }


@pytest.mark.parametrize(
    ("state", "passed"),
    [("FAIL", 1), ("NON_CERTIFYING", 3)],  # NON_CERTIFYING: a local-docker run, all cases passed
)
def test_e13_6_grid_shows_a_failed_or_non_certifying_run(
    h: Harness, state: str, passed: int
) -> None:
    h.put_run(state, passed, 3)
    assert h.grid()[h.sub].loop_tests == _badge(TestRunState(state), passed, 3)


def test_e13_6_a_sub_skill_without_a_run_has_no_loop_tests_badge(h: Harness) -> None:
    untested = h.sub_skill(h.workflow_id)
    h.put_run("PASS", 3, 3)
    rows = h.grid()
    assert rows[untested].loop_tests is None
    assert rows[h.sub].loop_tests == _badge(TestRunState.PASS, 3, 3)


def test_127_a_blocked_sub_skill_without_a_run_shows_the_blocked_badge(h: Harness) -> None:
    blocked = h.sub_skill(h.workflow_id)
    h.put_state("TESTING_BLOCKED", blocked)  # the infrastructure gave no verdict: no run stored
    assert h.grid()[blocked].loop_tests == _badge(TestRunState.BLOCKED, 0, 0)


def test_127_a_run_older_than_the_block_does_not_hide_it(h: Harness) -> None:
    h.put_run("PASS", 3, 3)
    h.put_state("TESTING_BLOCKED")
    assert h.grid()[h.sub].loop_tests == _badge(TestRunState.BLOCKED, 3, 3)


def test_127_leaving_testing_blocked_shows_the_run_badge_again(h: Harness) -> None:
    h.put_state("TESTING_BLOCKED")
    assert h.grid()[h.sub].loop_tests == _badge(TestRunState.BLOCKED, 0, 0)
    h.put_state("TESTING")  # the retry moved it on, and its run stored a verdict
    h.put_run("FAIL", 1, 3)
    assert h.grid()[h.sub].loop_tests == _badge(TestRunState.FAIL, 1, 3)


def test_e13_6_the_newest_run_is_the_badge(h: Harness) -> None:
    h.put_run("FAIL", 2, 3)
    h.put_run("PASS", 3, 3)
    other = h.sub_skill(h.workflow_id)
    h.put_run("PASS", 3, 3, sub=other)
    h.put_run("FAIL", 0, 3, sub=other)
    rows = h.grid()
    assert rows[h.sub].loop_tests == _badge(TestRunState.PASS, 3, 3)
    assert rows[other].loop_tests == _badge(TestRunState.FAIL, 0, 3)


def test_e13_6_another_tenants_run_never_shows_on_the_grid(h: Harness) -> None:
    h.put_run("PASS", 3, 3)
    h.put_run("FAIL", 0, 3, tenant=TENANT_B)  # newer, same Sub-Skill id, another tenant
    assert h.grid()[h.sub].loop_tests == _badge(TestRunState.PASS, 3, 3)


def test_e13_6_the_badges_of_n_sub_skills_take_one_query(h: Harness) -> None:
    subs = [h.sub] + [h.sub_skill(h.workflow_id) for _ in range(19)]
    for i, sub in enumerate(subs):
        h.put_run("PASS" if i % 2 else "FAIL", 3 if i % 2 else 1, 3, sub=sub)
    with h.statements() as seen:
        rows = h.grid()
    assert len(rows) == 20 and all(row.loop_tests is not None for row in rows.values())
    assert len([sql for sql in seen if "test_runs" in sql]) == 1


def _mirror(
    h: Harness,
    sub: uuid.UUID,
    run_no: int,
    stage: str,
    *,
    row_id: uuid.UUID | None = None,
    tenant: uuid.UUID = TENANT_A,
    project: uuid.UUID | None = None,
    subject_type: str = "sub_skill",
    deleted: bool = False,
) -> None:
    """One `temporal_runs` row about `sub`; `run_no` keeps (workflow id, run id) unique."""
    with h.sessions() as s:
        s.add(
            TemporalRun(
                id=row_id or uuid7(),
                tenant_id=tenant,
                project_id=project or uuid.UUID(h.project),
                temporal_workflow_id=f"sub-skill-build-{sub}",
                temporal_run_id=f"r{run_no}",
                type="SubSkillBuild",
                task_queue="build",
                subject_type=subject_type,
                subject_id=sub,
                state="RUNNING",
                current_stage=stage,
                deleted_at=datetime.now(UTC) if deleted else None,
            )
        )
        s.commit()


def test_e12_6b_t13_the_batched_latest_run_is_each_subjects_latest_run(h: Harness) -> None:
    none, one, many, filtered = (h.sub, *(h.sub_skill(h.workflow_id) for _ in range(3)))
    _mirror(h, one, 1, "check_libraries")
    older, middle, newest = uuid7(), uuid7(), uuid7()
    for run_no, row_id in enumerate((newest, older, middle)):  # inserted out of id order
        _mirror(h, many, run_no, f"stage-{run_no}", row_id=row_id)
    _mirror(h, filtered, 1, "render_skeleton")
    _mirror(h, filtered, 2, "deleted", deleted=True)  # newer, but soft-deleted
    _mirror(h, filtered, 3, "a project run", subject_type="project")  # same id, other type
    _mirror(h, filtered, 4, "elsewhere", project=uuid.uuid4())  # same tenant, other project
    ids = [none, one, many, filtered, uuid7()]  # the last one never existed
    with h.sessions() as s:
        repo = TemporalRunRepository(s, TenantContext(TENANT_A, uuid.UUID(h.project)))
        batched = repo.latest_for_subjects("sub_skill", ids)
        single = {i: repo.latest_for_subject("sub_skill", i) for i in ids}
        assert repo.latest_for_subjects("sub_skill", []) == {}
    assert {i: run.id for i, run in batched.items()} == {
        i: run.id for i, run in single.items() if run is not None
    }
    assert set(batched) == {one, many, filtered}
    assert batched[many].id == newest and batched[filtered].current_stage == "render_skeleton"


def test_e12_6b_t14_another_tenants_runs_are_never_the_latest(h: Harness) -> None:
    mine, theirs_only = h.sub, h.sub_skill(h.workflow_id)
    _mirror(h, mine, 1, "check_libraries")
    _mirror(h, mine, 2, "assemble", tenant=TENANT_B)  # newer, same subject id, another tenant
    _mirror(h, theirs_only, 1, "assemble", tenant=TENANT_B)
    with h.sessions() as s:
        repo = TemporalRunRepository(s, TenantContext(TENANT_A, uuid.UUID(h.project)))
        batched = repo.latest_for_subjects("sub_skill", [mine, theirs_only])
    assert {i: run.current_stage for i, run in batched.items()} == {mine: "check_libraries"}
    assert all(run.tenant_id == TENANT_A for run in batched.values())
    h.put_state("BUILDING", mine)
    assert h.grid()[mine].stage.value == "check_libraries"


@pytest.mark.parametrize("n", [5, 20])
def test_e12_6b_t15_the_grid_of_n_sub_skills_takes_one_temporal_runs_query(
    h: Harness, n: int
) -> None:
    subs = [h.sub] + [h.sub_skill(h.workflow_id) for _ in range(n - 1)]
    for i, sub in enumerate(subs):
        h.put_state("BUILDING", sub)
        if i % 2:
            _mirror(h, sub, 1, "check_libraries")
    with h.statements() as seen:
        rows = h.grid()
    assert {sub: rows[sub].stage.value for sub in subs} == {
        sub: "check_libraries" if i % 2 else "queued" for i, sub in enumerate(subs)
    }
    assert len([sql for sql in seen if "temporal_runs" in sql]) == 1


def test_e15_4b_t06_a_building_sub_skill_without_a_running_build_is_queued(h: Harness) -> None:
    """`generate` moved it to BUILDING; the scheduler has not started its build (no slot yet)."""
    h.put_state("BUILDING")
    body = BuildsResponse.model_validate(h.builds().json())
    assert body.sub_skills[0].stage.value == "queued" and body.active is True


def test_e15_4b_t07_it_leaves_the_queue_when_its_build_starts(h: Harness) -> None:
    h.put_state("BUILDING")
    h.put_stage("build_manifest")  # the build's run mirror is RUNNING
    [row] = BuildsResponse.model_validate(h.builds().json()).sub_skills
    assert row.stage.value == "build_manifest"


def test_e15_4b_t08_a_rebuild_waits_in_the_queue_behind_its_finished_run(h: Harness) -> None:
    h.put_stage("wait_retry")
    with h.sessions() as s:
        run = s.query(TemporalRun).one()
        run.state = "COMPLETED"  # last build's run ended; the rebuild is not started yet
        s.commit()
    h.put_state("BUILDING")
    [row] = BuildsResponse.model_validate(h.builds().json()).sub_skills
    assert row.stage.value == "queued"
