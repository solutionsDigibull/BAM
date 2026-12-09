# ruff: noqa: E501
"""Which execution path a migrated route takes. No identity imports (router import cycle)."""

from typing import Any

from sbam_contracts.api import ErrorCode

from sbam_api.core.conventions import ApiError


def runtime_for(app_state: Any) -> Any | None:
    """The mounted joined runtime. In `required` mode a missing runtime REFUSES (503); there is never a
    silent fallback to the legacy path."""
    runtime = getattr(app_state, "joined_commands", None)
    if runtime is None and getattr(app_state, "joined_mode", "off") == "required":
        raise ApiError(503, ErrorCode.SERVICE_UNAVAILABLE, "Customer commands are unavailable.")
    return runtime
