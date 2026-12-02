"""#1243: `GET /admin/models`, BAM's LLM task slots and the models serving them (read-only)."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from sbam_api.llm_slots.router import slot_rows
from sbam_contracts.llm_slots import LLM_SLOTS
from test_auth import FDE_A1, problem
from test_projects import Harness

ALIASES = Path(__file__).resolve().parents[3] / "compose" / "bifrost" / "aliases.json"


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def test_1243_t01_the_slot_catalog_equals_aliases_json() -> None:
    """The contract's copy and the generator's input never drift apart."""
    aliases = json.loads(ALIASES.read_text(encoding="utf-8"))
    keep = ("use", "primary", "fallback", "openai")
    assert LLM_SLOTS == {k: {f: v[f] for f in keep if f in v} for k, v in aliases.items()}


@pytest.mark.parametrize(
    ("mode", "sow_primary", "provider"),
    [
        ("bifrost", "openai/gpt-4.1", "OpenRouter"),
        ("openai", "gpt-4.1", "OpenAI"),
        ("mock", "sbam-sow-primary", "Mock (sbam-llm-mock)"),
    ],
)
def test_1243_t02_each_mode_names_the_models_that_serve(
    mode: str, sow_primary: str, provider: str
) -> None:
    rows = slot_rows(mode)  # type: ignore[arg-type]
    assert len(rows) == 2 * len(LLM_SLOTS)
    sow = [r for r in rows if r.slot == "sbam-sow"]
    assert [r.role for r in sow] == ["primary", "fallback"]
    assert sow[0].model == sow_primary and sow[0].provider == provider
    assert {r.status for r in rows} == ({"Mock"} if mode == "mock" else {"Active"})


def test_1243_t02_openai_mode_uses_the_openai_override() -> None:
    knowledge = [r for r in slot_rows("openai") if r.slot == "sbam-knowledge"]
    assert [r.model for r in knowledge] == ["gpt-4o-mini", "gpt-4o"]


def test_1243_t02_the_tier_follows_the_model() -> None:
    tiers = {(r.slot, r.role): r.tier for r in slot_rows("bifrost")}
    assert tiers[("sbam-isatvon", "primary")] == "Premium"  # gpt-4o
    assert tiers[("sbam-isatvon", "fallback")] == "Standard"  # gpt-4o-mini
    assert tiers[("sbam-sow", "primary")] == "Premium"  # gpt-4.1 (#1314)


def test_1243_t03_an_admin_reads_the_slots_and_an_fde_is_refused(h: Harness) -> None:
    res = h.call("GET", "/admin/models", h.admin_a())
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["mode"] in ("mock", "bifrost", "openai") and len(body["rows"]) == 2 * len(LLM_SLOTS)
    fde = h.realm.token(FDE_A1, realm_access={"roles": ["sbam-fde"]})
    problem(h.call("GET", "/admin/models", fde), 403, "WRONG_PORTAL")
