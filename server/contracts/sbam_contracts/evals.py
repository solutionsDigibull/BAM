"""Admin Evals (#1245): BAM's real quality results in the UI team's "Evals" table, read-only.

An eval suite here is one project's Sub-Skill test suite: Promptfoo's verdicts on sandbox runs
(`test_runs`, E13.6). Each Sub-Skill counts once, with its latest run, so a fixed Sub-Skill no
longer drags the score down. The score is cases passed over cases run.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from sbam_contracts._jsonschema import contract_schema


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvalSuite(_Strict):
    id: Annotated[str, Field(pattern=r"^EVAL-\d{2,3}$")]
    suite: str
    dataset: str  # "Model / Dataset": Sub-Skills and cases
    trigger: str
    score: str  # "Score / Last Result"
    owner: str
    updated: str  # dd-mm-yyyy of the latest run
    status: Literal["Passing", "Failing", "Non-certifying", "Blocked"]


class EvalsView(_Strict):
    """`GET /admin/evals`: one suite per project with test runs, newest run first."""

    rows: list[EvalSuite]


def schemas() -> dict[str, dict[str, Any]]:
    """File stem -> JSON Schema, for the committed files under `schemas/evals/`."""
    models: dict[str, type[BaseModel]] = {"eval_suite": EvalSuite, "evals_view": EvalsView}
    return {stem: contract_schema(model, f"evals/{stem}") for stem, model in models.items()}
