"""Admin License & Payments (#1246): the UI team's "License & Payments" table, stored per tenant.

Plans, seats and renewals the admin keeps in one place: seven fixed columns, rows edited, added and
deleted, saved together ("Apply N changes"). A record only: SBAM bills nothing and sends nothing. A
tenant that never saved gets `DEFAULT_LICENSES`, the wireframe's 5 rows.
"""

from typing import Annotated, Any, Final

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from sbam_contracts._jsonschema import contract_schema

MAX_LICENSE_ROWS: Final = 200

Cell = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
RowId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LicenseRow(_Strict):
    """One row of the table. `id` is the row's own key (stable across edits), not "License ID"."""

    id: RowId
    license_id: Cell = ""
    plan: Cell = ""
    seats: Cell = ""
    renewal: Cell = ""  # dd-mm-yyyy, as typed: a record, never acted on
    amount: Cell = ""
    billing_contact: Cell = ""
    status: Cell = ""


class Licenses(_Strict):
    """`PUT /admin/licenses`: every row, in table order. A row left out is deleted."""

    rows: list[LicenseRow] = Field(max_length=MAX_LICENSE_ROWS)


class LicensesView(_Strict):
    """`GET/PUT /admin/licenses`: the tenant's rows (the defaults until it saves its own)."""

    rows: list[LicenseRow]
    is_default: bool = Field(description="true while the tenant has not saved its own rows")


def _row(n: int, plan: str, seats: str, renewal: str, amount: str, status: str) -> LicenseRow:
    return LicenseRow(
        id=f"seed-lic-{n:02d}",
        license_id=f"LIC-{n:02d}",
        plan=plan,
        seats=seats,
        renewal=renewal,
        amount=amount,
        billing_contact="finance@digibull.ai",
        status=status,
    )


DEFAULT_LICENSES: Final = (
    _row(1, "Anthropic Team", "5", "01-12-2026", "$125 / month", "Paid"),
    _row(2, "OpenAI Business", "5", "15-12-2026", "$150 / month", "Paid"),
    _row(3, "GitHub Team", "4", "09-01-2027", "$16 / month", "Current"),
    _row(4, "Vercel Pro", "2", "21-11-2026", "$40 / month", "Current"),
    _row(5, "Figma Professional", "3", "05-03-2027", "$45 / month", "Current"),
)


def schemas() -> dict[str, dict[str, Any]]:
    """File stem -> JSON Schema, for the committed files under `schemas/admin_licenses/`."""
    models: dict[str, type[BaseModel]] = {
        "license_row": LicenseRow,
        "licenses": Licenses,
        "licenses_view": LicensesView,
    }
    return {
        stem: contract_schema(model, f"admin_licenses/{stem}") for stem, model in models.items()
    }
