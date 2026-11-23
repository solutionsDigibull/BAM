"""#784 part 2: `POST /admin/masters/parse` through the real app and auth, with a fake clamd."""

import sys
from pathlib import Path
from typing import Any

import pytest
from clamd_fake import FakeClamd
from fixtures import eicar_bytes
from test_auth import problem
from test_masters_import import ImportHarness, clamd, harness, quarantine_key

__all__ = ["clamd"]  # the fixture, used by name


@pytest.fixture
def h(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clamd: FakeClamd) -> ImportHarness:
    return harness(tmp_path, monkeypatch, clamd)


def parse(
    h: ImportHarness, data: bytes, filename: str = "agents.csv", token: str = "", query: str = ""
) -> Any:
    return h.call(
        "POST",
        f"/admin/masters/parse{query}",
        token or h.admin_a(),
        files={"file": (filename, data, "application/octet-stream")},
    )


def test_e784_parse_admin_gets_the_preview_and_nothing_is_written(
    h: ImportHarness, clamd: FakeClamd
) -> None:
    res = parse(h, b"Name,Kind\nBOM check,=1+1\n")
    assert res.status_code == 200, res.text
    assert res.json() == {
        "file_name": "agents.csv",
        "file_format": "csv",
        "sheets": [
            {
                "name": "agents",
                "headers": ["Name", "Kind"],
                "rows": [{"Name": "BOM check", "Kind": "=1+1"}],
                "row_count": 1,
                "truncated": False,
            }
        ],
        "warnings": [],
    }
    assert clamd.scans == 1 and h.counts() == (0, 0)
    assert h.actions("MASTERS_IMPORTED") == [] and h.actions("MASTERS_IMPORT_REJECTED") == []


def test_e784_parse_fde_is_refused_like_the_other_admin_masters_routes(h: ImportHarness) -> None:
    res = parse(h, b"a\n1\n", token=h.realm.token())
    assert res.status_code == h.call("GET", "/admin/masters/RULES", h.realm.token()).status_code
    assert res.status_code in (403, 404)


def test_e784_parse_eicar_is_422_malware_quarantined_like_import(h: ImportHarness) -> None:
    problem(parse(h, eicar_bytes()), 422, "MALWARE")
    [audit] = h.actions("MASTERS_IMPORT_REJECTED")
    assert audit.after is not None and audit.after["quarantine_key"] == quarantine_key(
        eicar_bytes()
    )


def test_e784_parse_oversize_is_413_and_never_scanned(h: ImportHarness, clamd: FakeClamd) -> None:
    problem(parse(h, b"a" * (15 * 1024 * 1024 + 1)), 413, "FILE_TOO_LARGE")
    problem(parse(h, b"a" * (16 * 1024 * 1024 + 1)), 413, "PAYLOAD_TOO_LARGE")
    assert clamd.scans == 0


def test_e784_parse_bad_extension_is_415_and_empty_is_422(h: ImportHarness) -> None:
    problem(parse(h, b"a,b\n", filename="agents.xls"), 415, "UNSUPPORTED_TYPE")
    problem(parse(h, b""), 422, "EMPTY")
    problem(parse(h, b"{bad", filename="a.json"), 422, "CORRUPT")


def csv_rows(n: int) -> bytes:
    return ("Name\n" + "".join(f"row {i}\n" for i in range(1, n + 1))).encode()


def test_e784_parse_preview_stays_50_rows_and_marks_the_rest_truncated(h: ImportHarness) -> None:
    [sheet] = parse(h, csv_rows(60)).json()["sheets"]
    assert (len(sheet["rows"]), sheet["row_count"], sheet["truncated"]) == (50, 60, True)
    assert parse(h, csv_rows(60)).json()["warnings"] == []  # a short preview is expected


def test_e784_parse_rows_all_returns_every_row_for_the_import(h: ImportHarness) -> None:
    body = parse(h, csv_rows(173), query="?rows=all").json()
    [sheet] = body["sheets"]
    assert (len(sheet["rows"]), sheet["row_count"], sheet["truncated"]) == (173, 173, False)
    assert sheet["rows"][-1] == {"Name": "row 173"} and body["warnings"] == []


def test_e784_parse_rows_all_over_the_bulk_limit_is_truncated_with_a_warning(
    h: ImportHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    router = sys.modules["sbam_api.masters.router"]  # the package exports the APIRouter as `router`
    monkeypatch.setattr(router, "MAX_BULK_ROWS", 100)  # the 5,000-row limit, scaled down
    body = parse(h, csv_rows(101), query="?rows=all").json()
    [sheet] = body["sheets"]
    assert (len(sheet["rows"]), sheet["row_count"], sheet["truncated"]) == (100, 101, True)
    assert body["warnings"] == ["agents: 101 rows, only the first 100 are returned"]
    problem(parse(h, csv_rows(1), query="?rows=some"), 422, "VALIDATION_ERROR")
