"""DIG-9: a rule cannot be created or versioned with an empty Rule / Type / Description."""

from collections.abc import Iterator
from pathlib import Path

import pytest
import test_projects
from test_1351_rules_lifecycle import DRAFT, rule
from test_masters_api import MastersHarness, engine_with_masters


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MastersHarness]:
    monkeypatch.setattr(test_projects, "sqlite_engine", engine_with_masters)
    yield MastersHarness(tmp_path)


@pytest.mark.parametrize("blank", ["", "   ", "\n\t "])
def test_dig9_a_blank_description_is_refused_with_422(h: MastersHarness, blank: str) -> None:
    res = h.post("RULES", {"payload": {**DRAFT, "rule_type_description": blank}})
    assert res.status_code == 422, res.text
    paths = [e["path"] for e in res.json()["errors"]]
    assert "payload.rule_type_description" in paths


def test_dig9_an_omitted_description_is_refused_too(h: MastersHarness) -> None:
    payload = {k: v for k, v in DRAFT.items() if k != "rule_type_description"}
    assert h.post("RULES", {"payload": payload}).status_code == 422


def test_dig9_a_new_version_cannot_blank_the_description(h: MastersHarness) -> None:
    made = rule(h)
    tag = h.call("GET", f"/admin/masters/RULES/{made['id']}", h.admin_a()).headers["ETag"]
    res = h.call(
        "POST",
        f"/admin/masters/RULES/{made['id']}/versions",
        h.admin_a(),
        json={"payload": {**DRAFT, "rule_type_description": " "}},
        headers={"if-match": tag},
    )
    assert res.status_code == 422, res.text


def test_dig9_a_real_description_still_saves(h: MastersHarness) -> None:
    assert rule(h)["row_label"] == "RULE-QUOTE-01"
