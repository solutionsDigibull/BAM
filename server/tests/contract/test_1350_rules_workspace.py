"""#1350: Admin Masters Rules workspace contracts (epic #1356).

The rule template fields are optional, so every stored rule stays valid; the derivation helpers
match the UI team's prototype (`BuLLMind_Masters/src/rulesTemplate.ts`); the RBAC, guardrail and
costing documents validate their shapes and ship the prototype's defaults.
"""

from datetime import date

import pytest
from pydantic import ValidationError
from sbam_contracts.masters import MasterStatus
from sbam_contracts.masters_v03 import ConditionOp, RuleFamily, RulesPayloadV03
from sbam_contracts.rules_workspace import (
    COSTING_DEFAULT,
    GUARDRAILS_DEFAULT,
    RBAC_CAPABILITIES,
    RBAC_DEFAULT,
    RBAC_ROLES,
    SETTING_DEFAULTS,
    SETTING_MODELS,
    CostingTables,
    CostTable,
    Guardrails,
    RbacMatrix,
    ReviewState,
    RuleLifecycle,
    RuleRejectRequest,
    RuleSettingKey,
    bump_owner_version,
    parse_owner_version,
    parse_rule_text,
    review_state,
    rule_category,
    rule_family,
    rule_lifecycle,
    rule_sim_text,
    sim_tokens,
    similarity,
)


def rule(**fields: object) -> RulesPayloadV03:
    return RulesPayloadV03.model_validate({"rule_id": "RULE-X", **fields})


# --- rule template fields -----------------------------------------------------------------------


def test_1350_a_stored_rule_without_the_new_fields_stays_valid() -> None:
    old = RulesPayloadV03.model_validate(
        {
            "rule_id": "RULE-POLICY-BOM",
            "rule_type_description": "RULE-BOM: EMS",
            "skill_ref": "SK-3",
        }
    )
    assert (old.intent, old.condition, old.review_date, old.family, old.category) == (
        "",
        [],
        "",
        "",
        "",
    )


def test_1350_the_template_fields_round_trip() -> None:
    full = rule(
        intent="Stop a quote with an unknown part",
        condition=[
            {"join": "IF", "field": "part_status", "op": "=", "value": "unknown"},
            {"join": "AND", "field": "qty", "op": ">=", "value": "1"},
        ],
        action="Escalate to the Planner",
        source_link="docs/quote-policy.pdf",
        review_date="2027-01-31",
        family="Validation",
        category="Quote checks",
        retired_reason="",
    )
    again = RulesPayloadV03.model_validate(full.model_dump(mode="json"))
    assert again == full and again.condition[1].op is ConditionOp.GE


@pytest.mark.parametrize(
    "bad",
    [
        {"review_date": "31-01-2027"},
        {"review_date": "soon"},
        {"family": "Marketing"},
        {"condition": [{"join": "UNLESS", "field": "x", "op": "=", "value": "1"}]},
        {"condition": [{"join": "IF", "field": "x", "op": "~", "value": "1"}]},
        {"condition": [{"join": "IF", "field": "x", "op": "=", "value": "1"}] * 21},
    ],
)
def test_1350_bad_template_fields_are_refused(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        rule(**bad)


# --- derivation (the prototype's rulesTemplate.ts) -----------------------------------------------


@pytest.mark.parametrize(
    ("status", "lifecycle"),
    [
        (MasterStatus.PROPOSED, RuleLifecycle.DRAFT),
        (MasterStatus.ILLUSTRATIVE, RuleLifecycle.DRAFT),
        (MasterStatus.APPROVED, RuleLifecycle.ACTIVE),
        (MasterStatus.RETIRED, RuleLifecycle.RETIRED),
    ],
)
def test_1350_lifecycle_maps_the_stored_status(
    status: MasterStatus, lifecycle: RuleLifecycle
) -> None:
    assert rule_lifecycle(status) is lifecycle


def test_1350_the_three_rule_text_shapes_parse() -> None:
    a = parse_rule_text("Rule / Type: RBAC / Policy; Description: Only managers approve")
    assert (a.shape, a.type, a.name) == ("A", "RBAC / Policy", "Only managers approve")
    b = parse_rule_text("Material Pricing · Calculation; price from the latest quote")
    assert (b.shape, b.type, b.name, b.desc) == (
        "B",
        "Calculation",
        "Material Pricing · Calculation",
        "price from the latest quote",
    )
    c = parse_rule_text("Rule / Type: Costing Rules · Estimation; approval: DigiBull")
    assert (c.shape, c.type, c.name, c.desc) == (
        "C",
        "",
        "Costing Rules · Estimation",
        "approval: DigiBull",
    )


@pytest.mark.parametrize(
    ("text", "family", "category"),
    [
        ("Rule / Type: RBAC / Policy; Description: x", RuleFamily.POLICY_AND_ACCESS, "RBAC"),
        ("Rule / Type: Inputs / Validation; Description: x", RuleFamily.VALIDATION, "Inputs"),
        ("Rule / Type: Chat / Prompt; Description: x", RuleFamily.RUNTIME, "Chat"),
        ("Rule / Type: Costing / Estimation; Description: x", RuleFamily.BUSINESS, "Costing"),
        (
            "Rule / Type: Routing / Decision/routing; Description: x",
            RuleFamily.BUSINESS,
            "Routing / Decision",
        ),
        ("Rule / Type: Plan / Optimization; Description: x", RuleFamily.OPTIMIZATION, "Plan"),
        ("Material Pricing · Calculation; from the quote", RuleFamily.BUSINESS, "Material Pricing"),
        ("Rule / Type: Something unusual", RuleFamily.BUSINESS, "General"),
    ],
)
def test_1350_family_and_category_follow_the_type(
    text: str, family: RuleFamily, category: str
) -> None:
    r = rule(rule_type_description=text)
    assert (rule_family(r), rule_category(r)) == (family, category)


def test_1350_an_explicit_family_or_seed_override_wins() -> None:
    assert rule_family(rule(rule_type_description="x / Prompt; y", family="Validation")) is (
        RuleFamily.VALIDATION
    )
    assert rule_category(rule(category="Mine")) == "Mine"
    seed = rule(rule_id="rule-policy-bom", rule_type_description="RULE-BOM: EMS")
    assert (rule_family(seed), rule_category(seed)) == (RuleFamily.BUSINESS, "BOM scrub")


def test_1350_owner_and_version_parse_and_bump() -> None:
    assert parse_owner_version("Owner: DigiBull; Version: draft-1") == ("DigiBull", "draft-1")
    assert parse_owner_version("Business owner: Planner") == ("Planner", "")
    assert (
        bump_owner_version("Owner: DigiBull; Version: draft-1")
        == "Owner: DigiBull; Version: draft-2"
    )
    assert bump_owner_version("Owner: DigiBull; Version: v9") == "Owner: DigiBull; Version: v10"
    assert bump_owner_version("Owner: DigiBull") == "Owner: DigiBull; Version: v2"
    assert bump_owner_version("") == "Version: v2"


def test_1350_near_duplicates_use_jaccard_on_stop_word_free_tokens() -> None:
    a = rule(
        rule_type_description="Rule / Type: BOM / Validation; Description: every part needs a price"
    )
    b = rule(
        rule_type_description="Rule / Type: BOM / Validation; Description: each part needs a price"
    )
    c = rule(
        rule_type_description="Rule / Type: RBAC / Policy; Description: managers approve quotes"
    )
    ta, tb, tc = (sim_tokens(rule_sim_text(r)) for r in (a, b, c))
    assert "the" not in sim_tokens("the price of the part")
    assert similarity(ta, tb) >= 0.8 > similarity(ta, tc)
    assert similarity(frozenset(), ta) == 0.0


@pytest.mark.parametrize(
    ("due", "state", "days"),
    [
        ("2026-12-01", ReviewState.OVERDUE, -1),
        ("2026-12-02", ReviewState.DUE_SOON, 0),
        ("2027-01-01", ReviewState.DUE_SOON, 30),
        ("2027-01-02", ReviewState.OK, 31),
        ("", ReviewState.NONE, None),
        ("not a date", ReviewState.NONE, None),
    ],
)
def test_1350_review_state_against_a_fixed_day(
    due: str, state: ReviewState, days: int | None
) -> None:
    assert review_state(due, today=date(2026, 12, 2)) == (state, days)


# --- rule settings documents ----------------------------------------------------------------------


def test_1350_every_setting_key_has_a_model_and_a_valid_default() -> None:
    assert set(SETTING_MODELS) == set(SETTING_DEFAULTS) == set(RuleSettingKey)
    for key, default in SETTING_DEFAULTS.items():
        assert isinstance(default, SETTING_MODELS[key])
        assert SETTING_MODELS[key].model_validate(default.model_dump(mode="json")) == default


def test_1350_rbac_matrix_is_eight_roles_by_twelve_capabilities() -> None:
    assert (len(RBAC_ROLES), len(RBAC_CAPABILITIES)) == (8, 12)
    assert len(RBAC_DEFAULT.cells) == 8 and all(len(r) == 12 for r in RBAC_DEFAULT.cells)
    rows = [list(r) for r in RBAC_DEFAULT.model_dump(mode="json")["cells"]]
    with pytest.raises(ValidationError):
        RbacMatrix.model_validate({"cells": rows[:7]})
    with pytest.raises(ValidationError):
        RbacMatrix.model_validate({"cells": [r[:11] for r in rows]})
    with pytest.raises(ValidationError):
        RbacMatrix.model_validate({"cells": [["maybe"] * 12] * 8})


def test_1350_guardrails_validate_priority_action_and_unique_ids() -> None:
    assert len(GUARDRAILS_DEFAULT.items) == 13
    one = GUARDRAILS_DEFAULT.items[0].model_dump(mode="json")
    with pytest.raises(ValidationError):
        Guardrails.model_validate({"items": [{**one, "priority": 101}]})
    with pytest.raises(ValidationError):
        Guardrails.model_validate({"items": [{**one, "action": "Delete everything"}]})
    with pytest.raises(ValidationError):
        Guardrails.model_validate({"items": [one, one]})


def test_1350_costing_needs_every_area_and_rectangular_tables() -> None:
    assert COSTING_DEFAULT.areas["Box Build"].rows[0][0] == "BB-SIMPLE"
    with pytest.raises(ValidationError):
        CostTable.model_validate({"cols": ["a", "b"], "rows": [["only one"]]})
    areas = COSTING_DEFAULT.model_dump(mode="json")["areas"]
    del areas["QA"]
    with pytest.raises(ValidationError):
        CostingTables.model_validate({"areas": areas})


def test_1350_a_reject_needs_a_reason() -> None:
    assert RuleRejectRequest(reason="Duplicate of RULE-1").reason
    for blank in ("", "   "):
        with pytest.raises(ValidationError):
            RuleRejectRequest(reason=blank)
