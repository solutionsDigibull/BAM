"""`GET /admin/evals` (#1245): one eval suite per project, from its Sub-Skills' latest test runs
(Promptfoo verdicts on sandbox runs). Admin only, the caller's tenant only. Read-only.
"""

import uuid
from collections.abc import Iterator
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from sbam_contracts.evals import EvalSuite, EvalsView
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, admin
from sbam_api.db.session import app_sessions
from sbam_api.evals.repository import EvalRunRepository, RunFact
from sbam_api.projects.repository import ProjectRepository

router = APIRouter(tags=["evals"])

Admin = Annotated[CurrentUser, Depends(admin)]
Status = Literal["Passing", "Failing", "Non-certifying", "Blocked"]


def db(request: Request) -> Iterator[Session]:
    with app_sessions(request.app.state)() as session:
        yield session


Db = Annotated[Session, Depends(db)]


def _status(states: set[str]) -> Status:
    if "FAIL" in states:
        return "Failing"
    if "BLOCKED" in states:
        return "Blocked"
    if "NON_CERTIFYING" in states:
        return "Non-certifying"
    return "Passing"


def suites(runs: list[RunFact], names: dict[uuid.UUID, str]) -> list[EvalSuite]:
    """One suite per project, the project with the newest run first."""
    by_project: dict[uuid.UUID, list[RunFact]] = {}
    for run in runs:
        by_project.setdefault(run.project_id, []).append(run)
    ordered = sorted(
        by_project.items(), key=lambda kv: max(r.created_at for r in kv[1]), reverse=True
    )
    rows: list[EvalSuite] = []
    for project_id, group in ordered:
        total = sum(r.total for r in group)
        passed = sum(r.passed for r in group)
        pct = f"{100 * passed / total:.1f}% pass" if total else "no cases"
        rows.append(
            EvalSuite(
                id=f"EVAL-{len(rows) + 1:02d}",
                suite=f"{names.get(project_id, 'Unknown project')} · Sub-Skill tests",
                dataset=f"{len(group)} Sub-Skills · {total} cases",
                trigger="On build (sandbox run)",
                score=f"{pct} ({passed}/{total})",
                owner="Build pipeline",
                updated=max(r.created_at for r in group).strftime("%d-%m-%Y"),
                status=_status({r.state for r in group}),
            )
        )
    return rows


@router.get("/admin/evals")
def list_evals(user: Admin, session: Db) -> EvalsView:
    ctx = user.context()
    runs = EvalRunRepository(session, ctx).latest_per_sub_skill()
    projects = ProjectRepository(session, ctx)
    names: dict[uuid.UUID, str] = {}
    for project_id in {r.project_id for r in runs}:
        project = projects.get(project_id)
        if project is not None:
            names[project_id] = project.name
    return EvalsView(rows=suites(runs, names))
