"""#1475 (DIG-35, AMS-IO-02): the masters workbook README lists every column, none blank.

Download template and Export both start from the committed `template.xlsx`. Its README was built
over the reference README's merged rows (A14:D14, A15:D15, A41:D41), which swallowed Systems /
tools, Assets and T · Tech stack, and Documents / Artifacts had no description. The README must
match `COLUMNS` row for row: the same tab, header and a non-empty description.
"""

import io

import openpyxl
from sbam_api.masters import exporter
from sbam_contracts.masters import MasterType
from sbam_contracts.masters_v03 import COLUMNS
from sbam_contracts.masters_workbook import README_TAB, TABS

EDITABLE = (
    MasterType.ORGANIZATION,
    MasterType.RULES,
    MasterType.AGENTS,
    MasterType.SKILLS,
    MasterType.TOOLING,
)
EXPECTED = [
    (TABS[t], header, description) for t in EDITABLE for _, header, description in COLUMNS[t]
]


def readme_rows() -> list[tuple[str, str, str]]:
    sheet = openpyxl.load_workbook(io.BytesIO(exporter.template()))[README_TAB]
    rows = [
        tuple("" if v is None else str(v) for v in row[:3])
        for row in sheet.iter_rows(min_row=5, values_only=True)
    ]
    return [(a, b, c) for a, b, c in rows if a in {TABS[t] for t in EDITABLE}]


def test_1475_t01_the_readme_lists_every_column_with_a_description() -> None:
    assert readme_rows() == EXPECTED
    assert all(header and description for _, header, description in EXPECTED)


def test_1475_t01_no_blank_rows_and_only_the_subtitle_is_merged() -> None:
    sheet = openpyxl.load_workbook(io.BytesIO(exporter.template()))[README_TAB]
    assert [str(r) for r in sheet.merged_cells.ranges] == ["A2:D2"]
    for row in sheet.iter_rows(min_row=5, values_only=True):
        if row[0]:
            assert row[1] and row[2], row


def test_1475_t02_the_field_guide_shows_the_same_dictionary() -> None:
    rows = exporter.master_types().readme.rows
    names = {(r[0], r[1]) for r in rows if r and len(r) > 2 and r[2]}
    for tab, header, _ in EXPECTED:
        assert (tab, header) in names, (tab, header)
