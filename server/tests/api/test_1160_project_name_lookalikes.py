"""Admin Projects SEC-BUG-01 / SEC-17 (#1160) and SEC-BUG-02 / SEC-18 (#1161): project names are
normalised before they are checked and stored, so look-alikes are duplicates and bidi controls
are gone. Same SQLite harness as test_projects.py.

Invisible characters are written with chr(), so this file has none in it.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest
from sbam_contracts.projects import ProjectCreate, normalise_name
from test_auth import problem
from test_projects import Harness

ZWSP, NBSP, BOM, EM_SPACE, RLO = chr(0x200B), chr(0xA0), chr(0xFEFF), chr(0x2003), chr(0x202E)


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


LOOKALIKES = {
    "zero-width-space": f"SE{ZWSP}C Alpha",
    "double-space": "SEC  Alpha",
    "no-break-space": f"SEC{NBSP}Alpha",
    "byte-order-mark": f"{BOM}SEC Alpha",
    "em-space": f"SEC{EM_SPACE}Alpha",
}


@pytest.mark.parametrize("name", LOOKALIKES.values(), ids=LOOKALIKES.keys())
def test_1160_t01_a_lookalike_of_an_existing_name_is_a_duplicate(h: Harness, name: str) -> None:
    h.create("SEC Alpha")
    res = h.call("POST", "/admin/projects", h.admin_a(), json={"name": name})
    problem(res, 409, "DUPLICATE_NAME")
    assert len(h.projects()) == 1


def test_1160_t02_a_rename_to_a_lookalike_is_a_duplicate(h: Harness) -> None:
    h.create("SEC Alpha")
    other = h.create("SEC Beta")
    res = h.call(
        "PATCH",
        f"/admin/projects/{other['id']}",
        h.admin_a(),
        headers={"if-match": '"1"'},
        json={"name": f"SEC{NBSP}{ZWSP}Alpha"},
    )
    problem(res, 409, "DUPLICATE_NAME")


def test_1160_t03_the_stored_name_is_the_normalised_one(h: Harness) -> None:
    assert h.create(f"  SE{ZWSP}C{NBSP}{NBSP} Gamma ")["name"] == "SEC Gamma"
    assert [p.name for p in h.projects()] == ["SEC Gamma"]


@pytest.mark.parametrize("name", ["bad\tname", "bad\nname", "bad\x07name"])
def test_1160_t04_control_characters_are_still_refused(h: Harness, name: str) -> None:
    body = problem(
        h.call("POST", "/admin/projects", h.admin_a(), json={"name": name}), 422, "VALIDATION_ERROR"
    )
    assert [e["path"] for e in body["errors"]] == ["name"]


def test_1160_a_name_of_only_invisible_characters_is_empty(h: Harness) -> None:
    res = h.call("POST", "/admin/projects", h.admin_a(), json={"name": f"{ZWSP}{RLO}{NBSP}"})
    problem(res, 422, "VALIDATION_ERROR")


def test_1161_t01_a_right_to_left_override_is_stripped(h: Harness) -> None:
    assert h.create(f"SEC {RLO}gnp.exe")["name"] == "SEC gnp.exe"


BIDI = [chr(c) for c in [*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F]]


@pytest.mark.parametrize("control", BIDI, ids=[f"U+{ord(c):04X}" for c in BIDI])
def test_1161_t02_every_bidi_control_is_removed(control: str) -> None:
    assert ProjectCreate(name=f"SEC {control}Alpha").name == "SEC Alpha"
    assert normalise_name(f"{control}x{control}") == "x"
