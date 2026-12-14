"""Admin System Settings (#1235): the UI team's "System Settings" table, stored per tenant.

The table is what the admin wireframe shows: seven fixed columns, rows the admin edits, adds and
deletes, saved together ("Apply N changes"). Values are stored and shown; nothing here changes how
SBAM behaves. A tenant that never saved gets `DEFAULT_SYSTEM_SETTINGS`, the wireframe's 8 rows.
`updated` is set by the server (dd-mm-yyyy) on rows that are new or changed.
"""

import re
from typing import Annotated, Any, Final

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from sbam_contracts._jsonschema import contract_schema

# The wireframe's column headers and their descriptions (the "field guide" header tooltips).
SETTING_COLUMNS: Final = (
    ("Setting ID", "Unique identifier for the workspace setting."),
    ("Setting", "Name of the configuration option."),
    ("Value", "Current value applied across the workspace."),
    (
        "Scope",
        "Where the setting applies: tenant, hosting, security, compliance or UI.",
    ),
    ("Owner", "Role responsible for the setting."),
    ("Updated", "Date the setting was last changed (dd-mm-yyyy)."),
    ("Status", "Whether the setting is active."),
)
MAX_SETTING_ROWS: Final = 200

Cell = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
RowId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


# "Session timeout" is the one setting whose value has a fixed shape (DIG-42): a whole number of
# minutes or hours, from 1 minute to 24 hours. Other settings stay free text.
SESSION_TIMEOUT_SETTING: Final = "session timeout"
SESSION_TIMEOUT_MESSAGE: Final = (
    'Session timeout must be a whole number of minutes or hours, for example "30 min" or "2 h" '
    "(1 minute to 24 hours)"
)
_DURATION = re.compile(
    r"^(\d{1,4})\s*(min|mins|minute|minutes|h|hr|hrs|hour|hours)$", re.IGNORECASE
)


def session_timeout_minutes(value: str) -> int | None:
    """The minutes in a valid session-timeout value, else None."""
    m = _DURATION.match(value.strip())
    if m is None:
        return None
    n = int(m.group(1)) * (1 if m.group(2).lower().startswith("m") else 60)
    return n if 1 <= n <= 24 * 60 else None


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SettingRow(_Strict):
    """One row of the table. `id` is the row's own key (stable across edits), not "Setting ID"."""

    id: RowId
    setting_id: Cell = ""
    setting: Cell = ""
    value: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""
    scope: Cell = ""
    owner: Cell = ""
    updated: Cell = ""  # set by the server on save; what the client sends is ignored
    status: Cell = ""

    @model_validator(mode="after")
    def _typed_values(self) -> "SettingRow":
        if (
            self.setting.casefold() == SESSION_TIMEOUT_SETTING
            and session_timeout_minutes(self.value) is None
        ):
            raise ValueError(SESSION_TIMEOUT_MESSAGE)
        return self


class SystemSettings(_Strict):
    """`PUT /admin/settings`: every row, in table order. A row left out is deleted."""

    rows: list[SettingRow] = Field(max_length=MAX_SETTING_ROWS)


class SystemSettingsView(_Strict):
    """`GET/PUT /admin/settings`: the tenant's rows (the defaults until it saves its own)."""

    rows: list[SettingRow]
    is_default: bool = Field(description="true while the tenant has not saved its own rows")


def _row(n: int, setting: str, value: str, scope: str, owner: str, status: str) -> SettingRow:
    return SettingRow(
        id=f"seed-set-{n:02d}",
        setting_id=f"SET-{n:02d}",
        setting=setting,
        value=value,
        scope=scope,
        owner=owner,
        updated="28-10-2026",
        status=status,
    )


DEFAULT_SYSTEM_SETTINGS: Final = (
    _row(1, "Instance name", "BuLLM", "Tenant", "Admin", "Active"),
    _row(2, "Environment", "Production", "Tenant", "Admin", "Active"),
    _row(3, "Region", "ap-south-1 · Mumbai", "Hosting", "Admin", "Active"),
    _row(4, "Timezone", "Asia/Calcutta", "Tenant", "Admin", "Active"),
    _row(5, "Session timeout", "30 min", "Security", "Admin", "Active"),
    _row(6, "Data residency", "India", "Compliance", "Admin", "Active"),
    _row(7, "Default theme", "System", "UI", "Per user", "Active"),
    _row(8, "Maintenance mode", "Off", "Tenant", "Admin", "Off"),
)


def schemas() -> dict[str, dict[str, Any]]:
    """File stem -> JSON Schema, for the committed files under `schemas/admin_settings/`."""
    models: dict[str, type[BaseModel]] = {
        "setting_row": SettingRow,
        "system_settings": SystemSettings,
        "system_settings_view": SystemSettingsView,
    }
    return {
        stem: contract_schema(model, f"admin_settings/{stem}") for stem, model in models.items()
    }
