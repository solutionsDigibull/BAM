"""Admin Observability (#1244): BAM's real signals and the tenant's LLM token usage, read-only.

The UI team's "Observability" table: what SBAM records and where (tracing, LLM call metering, the
audit log, health checks, structured logs, product analytics), each with its live configuration
and whether it is on, then one row per LLM task slot with this tenant's calls, tokens and cost
(from `llm_calls`). Alert rules and retention live in the deploy config, not here.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from sbam_contracts._jsonschema import contract_schema


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ObservabilitySignal(_Strict):
    id: Annotated[str, Field(pattern=r"^OBS-\d{2,3}$")]
    signal: str
    configuration: str
    scope: str
    owner: str
    updated: str  # dd-mm-yyyy: when the configuration was read (now)
    status: Literal["Enabled", "Off"]


class ObservabilityView(_Strict):
    """`GET /admin/observability`: the signals, then the token usage rows."""

    rows: list[ObservabilitySignal]


def schemas() -> dict[str, dict[str, Any]]:
    """File stem -> JSON Schema, for the committed files under `schemas/observability/`."""
    models: dict[str, type[BaseModel]] = {
        "observability_signal": ObservabilitySignal,
        "observability_view": ObservabilityView,
    }
    return {stem: contract_schema(model, f"observability/{stem}") for stem, model in models.items()}
