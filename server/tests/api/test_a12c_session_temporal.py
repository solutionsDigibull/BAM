"""A-12c (#670): the run routes use the request-scoped session (also inside `start_run`), and A-04
("gone on the very next request") still holds."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from a12c_support import count_sessions, opened_by
from sbam_api.core.ids import uuid7
from test_auth import FDE_A1, problem
from test_uploads import Harness as UploadsHarness


class Harness(UploadsHarness):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        self.client.app.state.settings.enable_ping = True  # type: ignore[attr-defined]
        self.runs = f"/projects/{self.project}/runs"

    def ping(self) -> Any:
        return self.call("POST", f"{self.runs}/ping", self.fde())


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def test_a12c_t01_starting_and_reading_a_run_open_one_session_each(h: Harness) -> None:
    assert h.ping().status_code == 202  # creates the users row
    count_sessions(h)
    opened, res = opened_by(h.ping)
    assert res.status_code == 202, res.text
    assert opened == 1  # auth, guard, handler and the run mirror share one
    run_id = res.json()["run"]["id"]
    opened, res = opened_by(lambda: h.call("GET", f"{h.runs}/{run_id}", h.fde()))
    assert res.status_code == 200 and res.json()["id"] == run_id
    assert opened == 1


def test_a12c_t02_an_unassigned_fde_is_refused_on_the_very_next_request(h: Harness) -> None:
    run_id = h.ping().json()["run"]["id"]
    assert h.call("GET", f"{h.runs}/{run_id}", h.fde()).status_code == 200
    h.members.assigned[FDE_A1] = set()
    problem(h.call("GET", f"{h.runs}/{run_id}", h.fde()), 404, "NOT_FOUND")
    problem(h.ping(), 404, "NOT_FOUND")


def test_a12c_t03_an_unknown_run_is_404(h: Harness) -> None:
    problem(h.call("GET", f"{h.runs}/{uuid7()}", h.fde()), 404, "NOT_FOUND")
