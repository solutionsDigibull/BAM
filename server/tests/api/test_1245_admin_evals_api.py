"""#1245: `GET /admin/evals`, each project's Sub-Skill test results (read-only)."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sbam_api.db.repository import TenantContext
from sbam_api.evals.repository import EvalRunRepository, RunFact
from sbam_api.evals.router import suites
from sbam_api.testruns.models import TestRunRow
from test_auth import FDE_A1, TENANT_A, problem
from test_projects import Harness

P1, P2 = uuid.uuid4(), uuid.uuid4()


def run(project: uuid.UUID, state: str, total: int, passed: int, day: int) -> RunFact:
    return RunFact(project, uuid.uuid4(), state, total, passed, datetime(2026, 11, day, tzinfo=UTC))


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    world = Harness(tmp_path)
    yield world


def test_1245_t01_one_suite_per_project_newest_first() -> None:
    rows = suites(
        [run(P1, "PASS", 10, 10, 20), run(P2, "FAIL", 8, 6, 25), run(P2, "PASS", 4, 4, 24)],
        {P1: "Acme", P2: "Innotech"},
    )
    assert [r.suite for r in rows] == ["Innotech · Sub-Skill tests", "Acme · Sub-Skill tests"]
    assert rows[0].model_dump() == {
        "id": "EVAL-01",
        "suite": "Innotech · Sub-Skill tests",
        "dataset": "2 Sub-Skills · 12 cases",
        "trigger": "On build (sandbox run)",
        "score": "83.3% pass (10/12)",
        "owner": "Build pipeline",
        "updated": "25-11-2026",
        "status": "Failing",
    }
    assert rows[1].status == "Passing" and rows[1].score == "100.0% pass (10/10)"


@pytest.mark.parametrize(
    ("states", "status"),
    [
        (["PASS", "NON_CERTIFYING"], "Non-certifying"),
        (["PASS", "BLOCKED"], "Blocked"),
        (["BLOCKED", "FAIL"], "Failing"),
    ],
)
def test_1245_t02_the_worst_state_wins(states: list[str], status: str) -> None:
    rows = suites([run(P1, s, 1, 1 if s == "PASS" else 0, 20) for s in states], {P1: "Acme"})
    assert rows[0].status == status


def test_1245_t03_an_admin_reads_it_and_an_fde_is_refused(h: Harness) -> None:
    bind = h.sessions.kw["bind"]
    for table in TestRunRow.metadata.sorted_tables:
        if table.name in {"sub_skills", "macro_skills", "code_attempts", "test_runs"}:
            table.create(bind, checkfirst=True)
    res = h.call("GET", "/admin/evals", h.admin_a())
    assert res.status_code == 200, res.text
    assert res.json() == {"rows": []}
    fde = h.realm.token(FDE_A1, realm_access={"roles": ["sbam-fde"]})
    problem(h.call("GET", "/admin/evals", fde), 403, "WRONG_PORTAL")


def test_1245_t04_a_sub_skills_only_run_is_not_dropped_by_other_sub_skills_history(
    h: Harness,
) -> None:
    """A Sub-Skill's newest run must be found regardless of how much more recent history other
    Sub-Skills have: a single most-recent-first row limit across the whole tenant would starve a
    quiet Sub-Skill out once enough other, noisier Sub-Skills exist."""
    bind = h.sessions.kw["bind"]
    for table in TestRunRow.metadata.sorted_tables:
        if table.name in {"sub_skills", "macro_skills", "code_attempts", "test_runs"}:
            table.create(bind, checkfirst=True)
    quiet_sub = uuid.uuid4()
    noisy_sub = uuid.uuid4()

    def row(sub_skill_id: uuid.UUID, state: str) -> TestRunRow:
        return TestRunRow(
            tenant_id=TENANT_A,
            project_id=P1,
            sub_skill_id=sub_skill_id,
            code_attempt_id=uuid.uuid4(),
            sandbox_run_id=uuid.uuid4(),
            suite_sha256="a" * 64,
            state=state,
            total=1,
            passed=1 if state == "PASS" else 0,
            failed=0 if state == "PASS" else 1,
        )

    with h.sessions() as s:
        s.add(row(quiet_sub, "FAIL"))  # the quiet Sub-Skill's one and only (so: its newest) run
        s.commit()
        for _ in range(10):  # the noisy Sub-Skill's history, all newer than the quiet run above
            s.add(row(noisy_sub, "PASS"))
            s.commit()

    with h.sessions() as s:
        facts = EvalRunRepository(s, TenantContext(TENANT_A)).latest_per_sub_skill()
    by_sub = {f.sub_skill_id: f for f in facts}
    assert set(by_sub) == {quiet_sub, noisy_sub}
    assert by_sub[quiet_sub].state == "FAIL"
    assert by_sub[noisy_sub].state == "PASS"
