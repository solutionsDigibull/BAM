"""#1200 (BUG-15, FT-82): the SOW API returns who approved a version and when. `author` is who
saved an edited version (null for a generation), so it never told the approver. The version
summary now carries `approved_by` / `approved_at`: null until an FDE approves, then the FDE's id
and the time, in the overview, the version list and the version itself (what Scope shows after a
reload). Approval stays a person's act: nothing here approves without the FDE's request."""

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from test_sow_approve_api import Harness


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def _approval(body: dict[str, object]) -> tuple[object, object]:
    return body.get("approved_by"), body.get("approved_at")


def test_1200_t04_no_approver_until_the_fde_approves(h: Harness) -> None:
    overview = h.get("").json()
    assert overview["approved"] is None
    assert _approval(overview["current"]) == (None, None)
    [item] = h.get("/versions").json()["items"]
    assert _approval(item) == (None, None)
    assert _approval(h.get("/versions/1").json()) == (None, None)
    assert h.pipeline.signals == []  # nothing told the pipeline


def test_1200_t04b_after_the_fde_approves_every_read_names_the_approver_and_time(
    h: Harness,
) -> None:
    res = h.approve(h.sha())
    assert res.status_code == 200, res.text
    approval = res.json()
    overview = h.get("").json()
    for summary in (
        overview["current"],
        overview["approved"],
        h.get("/versions").json()["items"][0],
        h.get("/versions/1").json(),
    ):
        assert summary["status"] == "APPROVED"
        assert summary["approved_by"] == approval["approved_by"] == h.row().approved_by
        assert datetime.fromisoformat(summary["approved_at"]) == datetime.fromisoformat(
            approval["approved_at"]
        )
        assert summary["author"] is None  # a generated version: author is not the approver
