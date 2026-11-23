"""Parse preview of an uploaded spreadsheet (#784 part 2): `POST /admin/masters/parse`.

The same file checks as the synchronous import (`importer`): at most 15 MB (413), then the ClamAV
scan (infected = 422 MALWARE, quarantined and audited; no verdict = 503). An .xlsx goes through the
import's container checks and is read by openpyxl in read-only, values-only mode, so a formula is
never evaluated (its cached value is read). CSV is stdlib `csv` (utf-8, delimiter sniffed), JSON is
a list of objects or `{sheet: [objects]}`. Nothing is stored or written for a clean file.

`limit` is how many data rows each sheet carries: the 50-row preview for the mapping step, or up to
the bulk import limit for the import itself; `truncated` marks a sheet with more rows than that.

ponytail: answered in the request threadpool like the import; move to Temporal if files grow.
"""

import csv
import hashlib
import io
import json
import zipfile
from collections.abc import Iterable, Sequence
from datetime import date, datetime, time
from pathlib import PurePath
from typing import Any

from sbam_contracts.api import ErrorCode, FieldError
from sbam_contracts.masters_parse import (
    MAX_PREVIEW_ROWS,
    FileFormat,
    MasterFileParseResult,
    ParsedSheet,
)
from sbam_contracts.masters_workbook import MAX_WORKBOOK_BYTES
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.masters.documents import TENANT_SCOPE_PROJECT
from sbam_api.masters.importer import _scan, open_workbook
from sbam_api.scan.clamd import ClamdSettings
from sbam_api.storage import StorageBackend, StorageScope

FORMATS: dict[str, FileFormat] = {".xlsx": "xlsx", ".csv": "csv", ".json": "json"}
_SNIFF_BYTES = 64 * 1024
_DELIMITERS = ",;\t|"

Sheets = tuple[list[ParsedSheet], list[str]]


def parse_file(
    session: Session,
    user: CurrentUser,
    settings: ClamdSettings,
    storage: StorageBackend,
    filename: str,
    data: bytes,
    limit: int = MAX_PREVIEW_ROWS,
) -> MasterFileParseResult:
    if len(data) > MAX_WORKBOOK_BYTES:
        raise ApiError(413, ErrorCode.FILE_TOO_LARGE, "The file is larger than 15 MB")
    file_format = FORMATS.get(PurePath(filename).suffix.lower())
    if file_format is None:
        raise ApiError(
            415,
            ErrorCode.UNSUPPORTED_TYPE,
            "Only .xlsx, .csv and .json files",
            errors=[FieldError(path="file", message="only .xlsx, .csv and .json are accepted")],
        )
    if not data.strip():
        raise _empty()
    scope = StorageScope(user.context().tenant_id, TENANT_SCOPE_PROJECT)
    sha256 = f"sha256:{hashlib.sha256(data).hexdigest()}"
    _scan(session, user, settings, storage, scope, sha256, data)
    reader = {"xlsx": _xlsx, "csv": _csv, "json": _json}[file_format]
    sheets, warnings = reader(filename, data, limit)
    if not sheets:
        raise _empty()
    return MasterFileParseResult(
        file_name=PurePath(filename).name[:255],
        file_format=file_format,
        sheets=sheets,
        warnings=warnings,
    )


def _empty() -> ApiError:
    return ApiError(422, ErrorCode.EMPTY, "The file holds no rows")


def _corrupt(message: str) -> ApiError:
    return ApiError(
        422,
        ErrorCode.CORRUPT,
        "The file can't be read",
        errors=[FieldError(path="file", message=message)],
    )


def _text(value: Any) -> str:
    """Cell text. A string is kept as is, so `=cmd` stays literal text."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    return str(value)


def _headers(cells: list[str]) -> list[str]:
    """Trailing blank header cells dropped; blanks named `Column n`, repeats `Name (2)`."""
    while cells and not cells[-1].strip():
        cells = cells[:-1]
    out: list[str] = []
    for number, cell in enumerate(cells, start=1):
        base = cell.strip() or f"Column {number}"
        name, n = base, 1
        while name in out:
            n += 1
            name = f"{base} ({n})"
        out.append(name)
    return out


def _sheet(
    name: str,
    rows: Iterable[Sequence[Any]],
    warnings: list[str],
    limit: int = MAX_PREVIEW_ROWS,
) -> ParsedSheet | None:
    """The first non-empty row is the header; empty rows are skipped and not counted. At most
    `limit` data rows are kept; all are counted."""
    headers: list[str] | None = None
    preview: list[dict[str, str]] = []
    count = 0
    wide = False
    for row in rows:
        cells = [_text(c) for c in row]
        if not any(c.strip() for c in cells):
            continue
        if headers is None:
            headers = _headers(cells)
            continue
        count += 1
        if any(c.strip() for c in cells[len(headers) :]):
            wide = True
        if len(preview) < limit:
            preview.append({h: cells[i] if i < len(cells) else "" for i, h in enumerate(headers)})
    title = name[:255] or "Sheet"
    if headers is None:
        warnings.append(f"{title}: empty, skipped")
        return None
    if wide:
        warnings.append(f"{title}: cells right of the last header are ignored")
    truncated = count > len(preview)
    if truncated and limit > MAX_PREVIEW_ROWS:  # a short preview is expected; a cut table is not
        warnings.append(f"{title}: {count} rows, only the first {limit} are returned")
    return ParsedSheet(
        name=title, headers=headers, rows=preview, row_count=count, truncated=truncated
    )


def _xlsx(filename: str, data: bytes, limit: int = MAX_PREVIEW_ROWS) -> Sheets:
    if not zipfile.is_zipfile(io.BytesIO(data)):
        raise _corrupt("not an .xlsx workbook")
    book = open_workbook(filename, data)  # the import's 415/422 container checks
    warnings: list[str] = []
    try:
        sheets = [
            _sheet(ws.title, ws.iter_rows(values_only=True), warnings, limit)
            for ws in book.worksheets
        ]
    finally:
        book.close()
    return [s for s in sheets if s is not None], warnings


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ApiError(
            422,
            ErrorCode.INVALID_ENCODING,
            "The file is not UTF-8",
            errors=[FieldError(path="file", message="save the file as UTF-8")],
        ) from None


def _csv(filename: str, data: bytes, limit: int = MAX_PREVIEW_ROWS) -> Sheets:
    text = _decode(data)
    try:
        dialect: Any = csv.Sniffer().sniff(text[:_SNIFF_BYTES], delimiters=_DELIMITERS)
    except csv.Error:
        dialect = csv.excel
    warnings: list[str] = []
    try:
        rows = csv.reader(io.StringIO(text), dialect)
        sheet = _sheet(PurePath(filename).stem, rows, warnings, limit)
    except csv.Error as exc:
        raise _corrupt(f"CSV: {exc}") from None
    return ([sheet] if sheet else []), warnings


def _json(filename: str, data: bytes, limit: int = MAX_PREVIEW_ROWS) -> Sheets:
    try:
        doc = json.loads(_decode(data))
    except (ValueError, RecursionError):
        raise _corrupt("not valid JSON") from None
    if isinstance(doc, list):
        tables: dict[str, Any] = {PurePath(filename).stem: doc}
    elif isinstance(doc, dict) and all(isinstance(v, list) for v in doc.values()):
        tables = doc
    else:
        raise _corrupt("expected a list of objects or {sheet: [objects]}")
    warnings: list[str] = []
    sheets: list[ParsedSheet] = []
    for name, items in tables.items():
        if not all(isinstance(item, dict) for item in items):
            raise _corrupt(f"{name}: every item must be an object")
        headers = list(dict.fromkeys(key for item in items for key in item))
        rows = [headers, *([_cell(item.get(h)) for h in headers] for item in items)]
        if sheet := _sheet(name, rows, warnings, limit):
            sheets.append(sheet)
    return sheets, warnings


def _cell(value: Any) -> Any:
    """Nested JSON is kept as its JSON text; scalars go through `_text`."""
    return json.dumps(value, ensure_ascii=False) if isinstance(value, dict | list) else value
