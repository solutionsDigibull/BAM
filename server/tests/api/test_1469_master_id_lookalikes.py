"""#1469 (DIG-33, AMS-ORG-05): a master id that looks like an existing one is the same id.

Ids are normalised before they are checked and stored (NFKC, look-alike dashes to "-", no format
characters, one space), so ORG-HQ-01 typed with a no-break hyphen or a zero-width space is refused
as a duplicate (409 CONFLICT) instead of creating a second ORG-HQ-01 row.

Invisible and look-alike characters are written with chr(), so this file has none in it.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
import test_projects
from sbam_contracts.masters import MasterType
from sbam_contracts.masters_v03 import OrganizationPayloadV03, normalise_id, stable_id
from test_auth import problem
from test_masters_api import MastersHarness, engine_with_masters

NB_HYPHEN, EN_DASH, MINUS, NBSP, ZWSP, BOM = (
    chr(0x2011),
    chr(0x2013),
    chr(0x2212),
    chr(0xA0),
    chr(0x200B),
    chr(0xFEFF),
)
ORG = "ORG-HQ-01"
LOOKALIKES = {
    "no-break-hyphen": f"ORG{NB_HYPHEN}HQ{NB_HYPHEN}01",
    "en-dash": f"ORG{EN_DASH}HQ-01",
    "minus-sign": f"ORG-HQ{MINUS}01",
    "zero-width-space": f"ORG-H{ZWSP}Q-01",
    "byte-order-mark": f"{BOM}ORG-HQ-01",
    "no-break-space-around": f"{NBSP}ORG-HQ-01{NBSP}",
    "fullwidth": "".join(chr(ord(c) + 0xFEE0) if c.isalnum() else c for c in ORG),
}


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MastersHarness]:
    monkeypatch.setattr(test_projects, "sqlite_engine", engine_with_masters)
    yield MastersHarness(tmp_path)


def org(value: str) -> dict[str, object]:
    return {"payload": {"org_id": value, "company_type": "HQ"}}


def org_rows(h: MastersHarness) -> list[str]:
    res = h.call("GET", "/admin/masters/ORGANIZATION?limit=200", h.admin_a())
    assert res.status_code == 200, res.text
    return [item["stable_id"] for item in res.json()["items"]]


@pytest.mark.parametrize("name", LOOKALIKES)
def test_1469_t01_a_lookalike_of_an_existing_id_is_a_duplicate(
    h: MastersHarness, name: str
) -> None:
    assert h.post("ORGANIZATION", org(ORG)).status_code == 201
    res = h.post("ORGANIZATION", org(LOOKALIKES[name]))
    body = problem(res, 409, "CONFLICT")
    assert ORG in body["detail"]
    assert org_rows(h).count(ORG) == 1
    assert len(org_rows(h)) == 1


def test_1469_t02_a_created_id_is_stored_normalised(h: MastersHarness) -> None:
    res = h.post("ORGANIZATION", org(f"{ZWSP}ORG{NB_HYPHEN}NEW{EN_DASH}07{NBSP}"))
    assert res.status_code == 201, res.text
    created = res.json()
    assert created["stable_id"] == "ORG-NEW-07"
    assert created["row_label"] == "ORG-NEW-07"
    assert created["payload"]["org_id"] == "ORG-NEW-07"


def test_1469_normalise_id_keeps_plain_ids_and_non_strings() -> None:
    assert normalise_id("RULE-CUSTOM-001") == "RULE-CUSTOM-001"
    assert normalise_id("  SK  01 ") == "SK 01"
    assert normalise_id(7) == 7
    model = OrganizationPayloadV03.model_validate({"org_id": LOOKALIKES["no-break-hyphen"]})
    assert stable_id(MasterType.ORGANIZATION, model) == ORG
