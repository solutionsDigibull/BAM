"""A-12c (#670), group 1: the workflows router uses the request-scoped session instead of opening
its own through `Depends(session_factory)`. One session per request on the whole path, and A-04
("gone on the very next request") still holds."""

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker
from test_auth import FDE_A1, problem
from test_workflows_api import Harness as WorkflowsHarness


class Counting(sessionmaker[Session]):
    """A sessionmaker that counts the sessions it hands out."""

    opened = 0

    def __call__(self, **local_kw: Any) -> Session:
        type(self).opened += 1
        return super().__call__(**local_kw)


class Harness(WorkflowsHarness):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        counting = Counting(self.sessions.kw["bind"], expire_on_commit=False)
        self.sessions = counting  # the user directory reads `self.sessions` on every call
        self.client.app.state.sessions = counting  # type: ignore[attr-defined]

    def opened_by(self, method: str, path: str, **kwargs: Any) -> tuple[int, Any]:
        before = Counting.opened
        res = self.call(method, path, self.fde(), **kwargs)
        return Counting.opened - before, res


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def test_a12c_t01_listing_workflows_opens_one_session(h: Harness) -> None:
    h.workflow()
    h.call("GET", h.path(), h.fde())  # the first request creates the users row
    opened, res = h.opened_by("GET", h.path())
    assert res.status_code == 200 and len(res.json()["items"]) == 1
    assert opened == 1


def test_a12c_t02_renaming_a_workflow_opens_one_session_and_commits(h: Harness) -> None:
    workflow = h.workflow()
    h.call("GET", h.path(), h.fde())
    opened, res = h.opened_by(
        "PATCH", h.path(workflow), json={"name": "Renamed"}, headers={"If-Match": '"1"'}
    )
    assert res.status_code == 200, res.text
    assert res.json()["name"] == "Renamed" and res.headers["etag"] == '"2"'
    assert opened == 1
    assert h.call("GET", h.path(), h.fde()).json()["items"][0]["name"] == "Renamed"  # committed


def test_a12c_t03_an_unassigned_fde_is_refused_on_the_very_next_request(h: Harness) -> None:
    """A-04: with the assignment removed, the next request is a 404, not served from a session or
    cache of the previous one."""
    h.workflow()
    assert h.call("GET", h.path(), h.fde()).status_code == 200
    h.members.assigned[FDE_A1] = set()
    problem(h.call("GET", h.path(), h.fde()), 404, "NOT_FOUND")
    problem(
        h.call(
            "PATCH", h.path(uuid.uuid4()), h.fde(), json={"name": "X"}, headers={"If-Match": '"1"'}
        ),
        404,
        "NOT_FOUND",
    )
