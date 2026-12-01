"""#1245: `GET /admin/evals`, each project's Sub-Skill test results (read-only)."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sbam_api.evals.repository import RunFact
from sbam_api.evals.router import suites
from sbam_api.testruns.models import TestRunRow
from test_auth import FDE_A1, problem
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
