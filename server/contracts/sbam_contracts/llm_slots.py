"""Admin Model Switching (#1243): BAM's LLM task slots, as the admin sees them.

Each Bifrost alias (`sbam-*`) is a task slot with a primary and a fallback model
(`compose/bifrost/aliases.json`, the generator's input). `LLM_SLOTS` is a copy of that file, kept
equal by a test, so the API can show it without reading compose files. Which models actually serve
depends on the provider mode (`LLM_PROVIDER`): `mock` (sbam-llm-mock), `bifrost` (OpenRouter) or
`openai` (OpenAI directly, with an alias's `openai` override). Read-only: switching a model means
regenerating Bifrost's config (compose/bifrost/README.md).
"""

from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from sbam_contracts._jsonschema import contract_schema

LLM_SLOTS: Final[dict[str, dict[str, Any]]] = {
    "sbam-ocr": {
        "use": "OCR of scanned pages/images (vision)",
        "primary": "openai/gpt-4o-mini",
        "fallback": "openai/gpt-4o",
    },
    "sbam-sow": {
        "use": "Staged SOW (SowDocument): plan, outline, per-module features",
        "primary": "openai/gpt-4.1",
        "fallback": "openai/gpt-4o",
    },
    "sbam-isatvon": {
        "use": "Macro and Sub-Skill extraction",
        "primary": "openai/gpt-4o",
        "fallback": "openai/gpt-4o-mini",
    },
    "sbam-codegen": {
        "use": "Function bodies (CodeBodies)",
        "primary": "openai/gpt-4o",
        "fallback": "openai/gpt-4o-mini",
    },
    "sbam-testgen": {
        "use": "Test scenarios + data (TestSuiteSpec)",
        "primary": "openai/gpt-4o-mini",
        "fallback": "openai/gpt-4o",
    },
    "sbam-corrector": {
        "use": "Correction (CorrectionPatch)",
        "primary": "openai/gpt-4o-mini",
        "fallback": "openai/gpt-4o",
    },
    "sbam-reviewer": {
        "use": "Reviews the generated diff against the Sub-Skill spec after all gates pass (WG-11). Cheap model, different from the coder.",  # noqa: E501 - copied from aliases.json
        "primary": "openai/gpt-4o-mini",
        "fallback": "openai/gpt-4o",
    },
    "sbam-repo-scout": {
        "use": "Scores repo candidates for a Sub-Skill on close calls (WG-11). Cheap model.",
        "primary": "openai/gpt-4o-mini",
        "fallback": "openai/gpt-4o",
    },
    "sbam-relevance": {
        "use": "How useful one parsed document is for the project's goal (RelevanceAnswer, #802)",
        "primary": "openai/gpt-4o-mini",
        "fallback": "openai/gpt-4o",
    },
    "sbam-verify": {
        "use": "Verify questions: five question/answer pairs written from a knowledge version's graph (KnowledgeVerifyAnswer)",  # noqa: E501 - copied from aliases.json
        "primary": "openai/gpt-4o-mini",
        "fallback": "openai/gpt-4o",
    },
    "sbam-rubric": {
        "use": "Promptfoo llm-rubric grading of free-text outputs in the sbam-promptfoo sidecar (E13.6c)",  # noqa: E501 - copied from aliases.json
        "primary": "openai/gpt-4o-mini",
        "fallback": "openai/gpt-4o",
    },
    "sbam-knowledge": {
        "use": "Cognee graph extraction and summaries in worker-knowledge (KnowledgeGraph JSON)",
        "primary": "google/gemini-3.8-flash",
        "fallback": "anthropic/claude-haiku-5.5",
        "openai": {"primary": "openai/gpt-4o-mini", "fallback": "openai/gpt-4o"},
    },
    "sbam-embed": {
        "use": "Cognee embeddings (1536 dimensions); the fallback is the same model, because another model would change the vector size",  # noqa: E501 - copied from aliases.json
        "primary": "openai/text-embedding-3-small",
        "fallback": "openai/text-embedding-3-small",
    },
}

ProviderMode = Literal["mock", "bifrost", "openai"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LlmSlotModel(_Strict):
    """One model of one slot: the primary (the default) or the fallback."""

    id: Annotated[str, Field(pattern=r"^MDL-\d{2,3}$")]
    slot: str
    use: str
    model: str
    provider: str
    tier: Literal["Premium", "Standard"]
    role: Literal["primary", "fallback"]
    status: Literal["Active", "Mock"]


class LlmSlotsView(_Strict):
    """`GET /admin/models`: every slot's two models under the current provider mode."""

    mode: ProviderMode
    rows: list[LlmSlotModel]


def schemas() -> dict[str, dict[str, Any]]:
    """File stem -> JSON Schema, for the committed files under `schemas/llm_slots/`."""
    models: dict[str, type[BaseModel]] = {
        "llm_slot_model": LlmSlotModel,
        "llm_slots_view": LlmSlotsView,
    }
    return {stem: contract_schema(model, f"llm_slots/{stem}") for stem, model in models.items()}
