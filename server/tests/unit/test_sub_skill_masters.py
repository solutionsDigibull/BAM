"""Pass 2 sees the Skills/Rules/Tooling masters and refuses invented skill/rule refs."""

import json
import uuid
from pathlib import Path

from sbam_contracts.isatvon_macros import SubSkillExtraction
from sbam_workers.isatvon.sub_skills import Source, _blocks, check_master_refs

SAMPLE = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures/isa14/ms01_1_structured.json").read_text(
        "utf-8"
    )
)
MASTERS = {
    "SKILLS": {"SK-01": "skill: RFQ Intake"},
    "RULES": {"RULE-POLICY-BOM": "rule_type_description: Policy / BOM"},
    "TOOLING": {"TF-01": "tool_name: Claude Code"},
}


def source(masters: dict[str, dict[str, str]]) -> Source:
    return Source(
        uuid.uuid4(), uuid.uuid4(), "MS01_Access", "Access", "d", None, [], {}, [], masters
    )


def answer(skill_ref: str | None, rule_refs: list[str]) -> SubSkillExtraction:
    sub = json.loads(json.dumps(SAMPLE))
    sub["skill_metadata"]["skill_ref"] = skill_ref
    sub["skill_metadata"]["rule_refs"] = rule_refs
    return SubSkillExtraction.model_validate(
        {"sub_skills": [{"sow_refs": ["F-ACCESS-1"], "sub_skill": sub}]}
    )


def test_masters_block_lists_every_entry() -> None:
    block = _blocks(source(MASTERS))["masters"]
    assert (
        "SKILLS SK-01: skill: RFQ Intake" in block
        and "TOOLING TF-01" in block
        and "RULE-POLICY-BOM" in block
    )
    assert _blocks(source({}))["masters"] == "(none)"


def test_known_refs_pass() -> None:
    assert check_master_refs(source(MASTERS))(answer("SK-01", ["RULE-POLICY-BOM"])) == ()
    assert check_master_refs(source(MASTERS))(answer(None, [])) == ()


def test_invented_refs_are_reasked_with_the_real_ids() -> None:
    errors = check_master_refs(source(MASTERS))(answer("SK-99", ["RULE-MADE-UP"]))
    assert any("UNKNOWN_SKILL_REF" in e and "SK-01" in e for e in errors)
    assert any("UNKNOWN_RULE_REF" in e and "RULE-POLICY-BOM" in e for e in errors)
    # no masters at all: any ref is invented, and the hint says to leave it empty
    assert "leave skill_ref null" in check_master_refs(source({}))(answer("SK-01", []))[0]
