"""#784 part 2: the spreadsheet readers of `POST /admin/masters/parse`, without the app or clamd."""

import io
import json
from typing import Any

import openpyxl
import pytest
from sbam_api.core.conventions import ApiError
from sbam_api.masters import parse


def xlsx(*rows: list[Any], literal: tuple[int, int] | None = None) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Agents"
    for row in rows:
        sheet.append(row)
    if literal is not None:  # a string cell that starts with "=", not a formula
        sheet.cell(*literal).data_type = "s"
    book.create_sheet("Blank")
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def refused(exc: pytest.ExceptionInfo[ApiError], status: int, code: str) -> None:
    assert exc.value.status == status and exc.value.code == code


def test_e784_parse_xlsx_headers_rows_and_count() -> None:
    sheets, warnings = parse._xlsx("a.xlsx", xlsx([None], ["Name", "Kind", None], ["A1", 3.0]))
    [sheet] = sheets
    assert sheet.name == "Agents" and sheet.headers == ["Name", "Kind"]
    assert sheet.rows == [{"Name": "A1", "Kind": "3"}] and sheet.row_count == 1
    assert warnings == ["Blank: empty, skipped"]


def test_e784_parse_xlsx_formula_is_never_evaluated() -> None:
    data = xlsx(["Name", "Total", "Note"], ["x", "=1+1", "=HYPERLINK(1)"], literal=(2, 3))
    [sheet], _ = parse._xlsx("a.xlsx", data)
    # openpyxl wrote no cached value for the formula: it reads empty, never "2" or the formula
    assert sheet.rows == [{"Name": "x", "Total": "", "Note": "=HYPERLINK(1)"}]


def test_e784_parse_xlsx_not_a_zip_is_422() -> None:
    with pytest.raises(ApiError) as exc:
        parse._xlsx("a.xlsx", b"just text")
    refused(exc, 422, "CORRUPT")


def test_e784_parse_csv_sniffs_the_delimiter_and_keeps_bom_free_headers() -> None:
    data = "﻿Name;Role\nAda;=cmd|' /C calc'!A0\n\nBob;+1\n".encode()
    [sheet], warnings = parse._csv("people.csv", data)
    assert sheet.name == "people" and sheet.headers == ["Name", "Role"]
    assert sheet.rows == [
        {"Name": "Ada", "Role": "=cmd|' /C calc'!A0"},
        {"Name": "Bob", "Role": "+1"},
    ]
    assert sheet.row_count == 2 and warnings == []


def test_e784_parse_csv_injection_looking_cells_stay_text() -> None:
    data = b"a,b,c,d\n=1+1,+2,-3,@SUM(A1)\n"
    [sheet], _ = parse._csv("x.csv", data)
    assert sheet.rows == [{"a": "=1+1", "b": "+2", "c": "-3", "d": "@SUM(A1)"}]


def test_e784_parse_preview_is_capped_at_50_rows_count_is_total() -> None:
    data = ("id\n" + "".join(f"{n}\n" for n in range(120))).encode()
    [sheet], _ = parse._csv("x.csv", data)
    assert len(sheet.rows) == 50 and sheet.row_count == 120
    assert sheet.rows[-1] == {"id": "49"}


def test_e784_parse_duplicate_and_blank_headers_are_named() -> None:
    [sheet], warnings = parse._csv("x.csv", b"a,,a\n1,2,3,4\n")
    assert sheet.headers == ["a", "Column 2", "a (2)"]
    assert warnings == ["x: cells right of the last header are ignored"]


def test_e784_parse_csv_not_utf8_is_422() -> None:
    with pytest.raises(ApiError) as exc:
        parse._csv("x.csv", "Name\nJosé\n".encode("cp1252"))
    refused(exc, 422, "INVALID_ENCODING")


def test_e784_parse_json_list_and_named_sheets() -> None:
    rows = [{"Name": "A", "Tags": ["x"]}, {"Name": "B", "Live": True, "N": None}]
    [sheet], _ = parse._json("agents.json", json.dumps(rows).encode())
    assert sheet.name == "agents" and sheet.headers == ["Name", "Tags", "Live", "N"]
    assert sheet.rows[0] == {"Name": "A", "Tags": '["x"]', "Live": "", "N": ""}
    assert sheet.rows[1]["Live"] == "TRUE" and sheet.row_count == 2
    sheets, _ = parse._json("w.json", json.dumps({"S1": rows, "S2": []}).encode())
    assert [s.name for s in sheets] == ["S1"]


@pytest.mark.parametrize("body", [b"{bad", b'"text"', b"[1, 2]", b'{"S": {"a": 1}}'])
def test_e784_parse_json_wrong_shape_is_422(body: bytes) -> None:
    with pytest.raises(ApiError) as exc:
        parse._json("x.json", body)
    refused(exc, 422, "CORRUPT")


@pytest.mark.parametrize("body", [b"", b"  \n", b"\n\n,,\n"])
def test_e784_parse_empty_file_is_422(body: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parse, "_scan", lambda *a: None)
    user: Any = type("U", (), {"context": lambda self: type("C", (), {"tenant_id": None})()})()
    with pytest.raises(ApiError) as exc:
        parse.parse_file(None, user, None, None, "x.csv", body)  # type: ignore[arg-type]
    refused(exc, 422, "EMPTY")


@pytest.mark.parametrize("name", ["x.xls", "x.xlsm", "x.txt", "x"])
def test_e784_parse_other_extension_is_415(name: str) -> None:
    with pytest.raises(ApiError) as exc:
        parse.parse_file(None, None, None, None, name, b"a,b\n")  # type: ignore[arg-type]
    refused(exc, 415, "UNSUPPORTED_TYPE")
