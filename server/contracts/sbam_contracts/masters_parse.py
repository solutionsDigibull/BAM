"""Parse preview of an uploaded spreadsheet for the Admin Masters mapping steps (#784, part 2).

`POST /admin/masters/parse` reads an `.xlsx`, `.csv` or `.json` file and answers its sheets: the
header row, its data rows and the total data-row count. The preview carries up to
`MAX_PREVIEW_ROWS` rows; the full table (`?rows=all`) up to `MAX_BULK_ROWS`, the bulk import limit,
and `truncated` says when rows were left out. It is read-only: the client maps the columns and
writes through `POST /admin/masters/{master_type}/bulk`.

Every cell is a string. A value that starts with `=`, `+`, `-` or `@` is kept as literal text; a
formula is never evaluated (an .xlsx gives its cached value).
"""

from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from sbam_contracts._jsonschema import contract_schema
from sbam_contracts.masters_v03 import MAX_BULK_ROWS

MAX_PREVIEW_ROWS: Final = 50

FileFormat = Literal["xlsx", "csv", "json"]


class ParsedSheet(BaseModel):
    """One sheet (an .xlsx tab, the CSV, or one JSON array): the first non-empty row is the
    header; `rows` maps each header to the cell text."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(min_length=1, max_length=255)]
    headers: list[str]
    rows: Annotated[list[dict[str, str]], Field(max_length=MAX_BULK_ROWS)]
    row_count: Annotated[int, Field(ge=0, description="Data rows in the sheet, not only `rows`")]
    truncated: Annotated[
        bool, Field(description="`row_count` is more than `rows`: the sheet was not sent in full")
    ] = False


class MasterFileParseResult(BaseModel):
    """`200` body of `POST /admin/masters/parse`."""

    model_config = ConfigDict(extra="forbid")

    file_name: Annotated[str, Field(max_length=255)]
    file_format: FileFormat
    sheets: list[ParsedSheet]
    warnings: list[str] = []


def schemas() -> dict[str, dict[str, Any]]:
    """File stem -> JSON Schema, for the committed files under `schemas/masters_parse/`."""
    return {"result": contract_schema(MasterFileParseResult, "masters_parse/result")}
