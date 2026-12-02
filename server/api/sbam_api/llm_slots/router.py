"""`GET /admin/models` (#1243): every LLM task slot's primary and fallback model under the current
provider mode (`LLM_PROVIDER`). Platform data, the same for every tenant; read-only, because a
switch means regenerating Bifrost's config. Admin only.
"""

import re
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from sbam_contracts.llm_slots import LLM_SLOTS, LlmSlotModel, LlmSlotsView, ProviderMode

from sbam_api.core.auth import CurrentUser, admin

router = APIRouter(tags=["llm-slots"])

Admin = Annotated[CurrentUser, Depends(admin)]

PROVIDER = {"mock": "Mock (sbam-llm-mock)", "bifrost": "OpenRouter", "openai": "OpenAI"}
_STANDARD = re.compile(r"mini|haiku|flash|small|nano", re.IGNORECASE)  # the cheaper models


def _model(slot: str, role: Literal["primary", "fallback"], mode: ProviderMode) -> str:
    spec = LLM_SLOTS[slot]
    if mode == "mock":
        return f"{slot}-{role}"  # what sbam-llm-mock answers as
    if mode == "openai":
        return str((spec.get("openai") or spec)[role]).removeprefix("openai/")
    return str(spec[role])


def slot_rows(mode: ProviderMode) -> list[LlmSlotModel]:
    """Two rows per slot (primary, then fallback), in the order of aliases.json."""
    rows: list[LlmSlotModel] = []
    for slot, spec in LLM_SLOTS.items():
        for role in ("primary", "fallback"):
            model = _model(slot, role, mode)
            tier = _model(slot, role, "bifrost")  # the tier is the real model's, mock or not
            rows.append(
                LlmSlotModel(
                    id=f"MDL-{len(rows) + 1:02d}",
                    slot=slot,
                    use=str(spec["use"]),
                    model=model,
                    provider=PROVIDER[mode],
                    tier="Standard" if _STANDARD.search(tier) else "Premium",
                    role=role,
                    status="Mock" if mode == "mock" else "Active",
                )
            )
    return rows


@router.get("/admin/models")
def list_models(user: Admin, request: Request) -> LlmSlotsView:
    mode: ProviderMode = request.app.state.settings.llm_provider
    return LlmSlotsView(mode=mode, rows=slot_rows(mode))
