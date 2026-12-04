"""Staged SOW generation (`SOW_GENERATION_MODE=staged`) and the SOW's trimmed masters.

The world of test_sow_generate.py (a real OKF bundle, SQLite) with a fake Bifrost that answers the
plan call with a two-module SOW and each module call with that module's features, citing a chunk it
was shown. No real model.
"""

import asyncio
import copy
import dataclasses
import json
import re
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from knowledge_db import World
from llm_db import FakeBifrost, completion, settings
from sbam_contracts.sow import SowDocument
from sbam_workers.sow.context import rule_ids_of, sow_masters
from sbam_workers.sow.generate import SowDeps, generate_version
from sbam_workers.sow.grounding import check_grounding, numbers_in
from test_sow_generate import FIXTURE, Gen

PLAN_HEAD = "You are the SOW Generator"
OUTLINE_HEAD = "You decide the modules"
FEATURES_HEAD = "You write the features of ONE module"


def first_chunk(user: str) -> tuple[str, str]:
    found = re.search(r"\[chunk (\S+) doc=(\S+) ", user)
    assert found, user
    return found.group(1), found.group(2)


def cite(user: str) -> list[dict[str, Any]]:
    ref, doc = first_chunk(user)
    return [{"okf_ref_id": ref, "document_version_id": doc, "location": {"page": 99}}]


def plan_of(user: str) -> str:
    """The MS01.1 SOW plus a second module with one short draft feature, all citing one chunk."""
    body: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    body["rules_constraints"]["rule_refs"] = []
    extra = copy.deepcopy(body["modules"][0]) | {"id": "M-QUALITY", "name": "Quality"}
    body["modules"].append(extra)
    draft = copy.deepcopy(body["features"][0]) | {"id": "F-QUALITY-1", "module_id": "M-QUALITY"}
    body["features"].append(draft)

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "citations" in node:
                node["citations"] = cite(user)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(body)
    return json.dumps(body)


def outline_of(user: str, covers: tuple[list[int], list[int]] = ([1], [2])) -> str:
    """Two modules: M-ACCESS and M-QUALITY, covering the in-scope items given."""
    body = json.loads(FIXTURE.read_text(encoding="utf-8"))["modules"][0]
    modules = [
        body | {"id": "M-ACCESS", "covers": covers[0], "citations": cite(user)},
        body | {"id": "M-QUALITY", "name": "Quality", "covers": covers[1], "citations": cite(user)},
    ]
    return json.dumps({"modules": modules})


def module_of(user: str) -> str:
    found = re.search(r'"id": "(M-[A-Z]+)"', user.split('<data name="module">', 1)[1])
    assert found, user
    return found.group(1)


def features_of(user: str, count: int = 3, module: str | None = None) -> str:
    """`count` full features for the module shown, each citing a chunk this call was sent."""
    template = json.loads(FIXTURE.read_text(encoding="utf-8"))["features"][0]
    module_id = module or module_of(user)
    features = [
        template
        | {
            "id": f"F-X-{n}",
            "module_id": module_id,
            "name": f"Step {n}",
            "action": f"Full action {n}.",
            "citations": cite(user),
        }
        for n in range(1, count + 1)
    ]
    return json.dumps({"features": features})


class Router(FakeBifrost):
    """Answers each request by its system prompt."""

    def __init__(
        self,
        plan: Callable[[str], str] = plan_of,
        features: Callable[[str], str] = features_of,
        outline: Callable[[str], str] = outline_of,
    ) -> None:
        super().__init__([])
        self.plan, self.features, self.outline = plan, features, outline
        self.outlines = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        if system.startswith(FEATURES_HEAD):
            text = self.features(user)
        elif system.startswith(OUTLINE_HEAD):
            self.outlines += 1
            text = self.outline(user)
        else:
            text = self.plan(user)
        return httpx.Response(200, json=completion(text))

    def asked(self, head: str) -> list[dict[str, Any]]:
        return [r for r in self.requests if r["messages"][0]["content"].startswith(head)]


@pytest.fixture
def g(tmp_path: Path) -> Iterator[Gen]:
    yield Gen(World(tmp_path, threaded=True))


def run(g: Gen, bifrost: FakeBifrost) -> uuid.UUID:
    deps: SowDeps = dataclasses.replace(g.deps(bifrost), mode="staged")
    return asyncio.run(generate_version(deps, g.ref, g.scope()))


def test_staged_t01_one_plan_call_then_one_call_per_module_writes_its_features(g: Gen) -> None:
    bifrost = Router()
    version_id = run(g, bifrost)
    [v] = g.versions()
    assert (v.id, v.state) == (version_id, "GENERATED")
    doc = SowDocument.model_validate(v.structured)
    assert len(bifrost.asked(PLAN_HEAD)) == 1 and len(bifrost.asked(OUTLINE_HEAD)) == 1
    assert len(bifrost.asked(FEATURES_HEAD)) == 2  # one per module of the outline
    # each module's draft features were replaced by its full ones, numbered by SBAM in module order
    assert [f.id for f in doc.features] == [
        *(f"F-ACCESS-{n}" for n in (1, 2, 3)),
        *(f"F-QUALITY-{n}" for n in (1, 2, 3)),
    ]
    assert all(f.action.startswith("Full action") for f in doc.features)
    chunks = {c.id: c for c in g.bundle().chunks}
    for f in doc.features:  # short refs became OKF ids with the bundle's own location
        [c] = f.citations
        assert c.okf_ref_id in chunks  # type: ignore[union-attr]
    # the module call sees the plan as its frame, its module and the next module
    first = bifrost.asked(FEATURES_HEAD)[0]["messages"][1]["content"]
    assert '<data name="sow">' in first and '"M-ACCESS"' in first
    assert '<data name="next_module">\nM-QUALITY' in first
    assert v.verification is None  # DF-30: every module's features were checked


def test_staged_t02_a_module_whose_answer_keeps_failing_keeps_its_draft_features(g: Gen) -> None:
    bifrost = Router(features=lambda user: features_of(user, module="M-OTHER"))
    run(g, bifrost)
    [v] = g.versions()
    doc = SowDocument.model_validate(v.structured)
    assert v.state == "GENERATED"
    # the draft features of the plan pass, both modules
    assert [f.module_id for f in doc.features] == ["M-ACCESS", "M-ACCESS", "M-QUALITY"]
    # each module call was re-asked with the code, never with document text
    retries = [r for r in bifrost.asked(FEATURES_HEAD) if len(r["messages"]) > 2]
    assert retries and "MODULE_MISMATCH" in retries[0]["messages"][-1]["content"]
    # DF-30: the FDE is told which modules kept the unchecked draft
    assert v.verification == {
        "unverified_modules": ["M-ACCESS", "M-QUALITY"],
        "first_pass_used": False,
    }


def test_df30_a_merged_document_that_fails_its_check_is_marked_first_pass_used(
    g: Gen, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The merged check "cannot happen" to fail when every answer passed its own, but if it does the
    first pass is shown as it is, and the version now says so instead of only logging it."""
    from sbam_workers.sow import generate

    real = generate.check_document
    made = {"n": 0}

    def check_document(context: Any) -> Any:
        made["n"] += 1
        if made["n"] == 1:  # the plan pass: checked for real
            return real(context)
        return lambda doc: ("FORCED_MERGED_FAILURE",)  # the merged document

    monkeypatch.setattr(generate, "check_document", check_document)
    run(g, Router())
    [v] = g.versions()
    assert v.state == "GENERATED"
    assert v.verification == {"unverified_modules": [], "first_pass_used": True}


def test_staged_t04_an_in_scope_item_no_module_covers_is_reasked(g: Gen) -> None:
    answers = iter([([1], [1]), ([1], [2])])  # item 2 uncovered, then covered
    bifrost = Router(outline=lambda user: outline_of(user, next(answers)))
    run(g, bifrost)
    [second] = [r for r in bifrost.asked(OUTLINE_HEAD) if len(r["messages"]) > 2]
    assert "in_scope.2: UNCOVERED_SCOPE" in second["messages"][-1]["content"]
    [v] = g.versions()
    assert v.structured is not None
    assert [m["id"] for m in v.structured["modules"]] == ["M-ACCESS", "M-QUALITY"]


def test_staged_t05_an_outline_that_keeps_failing_keeps_the_plans_modules(g: Gen) -> None:
    bifrost = Router(outline=lambda user: outline_of(user, ([1], [9])))  # 9 is no in-scope item
    run(g, bifrost)
    [v] = g.versions()
    assert v.state == "GENERATED"
    assert v.structured is not None
    assert [m["id"] for m in v.structured["modules"]] == ["M-ACCESS", "M-QUALITY"]  # the plan's
    asked = bifrost.asked(OUTLINE_HEAD)[-1]["messages"][-1]["content"]
    assert "UNKNOWN_SCOPE_ITEM" in asked and "UNCOVERED_SCOPE" in asked


def test_staged_t06_a_feature_with_an_invented_number_is_reasked(g: Gen) -> None:
    calls = {"n": 0}

    def features(user: str) -> str:
        calls["n"] += 1
        body = json.loads(features_of(user))
        if calls["n"] == 1:  # first answer of the first module invents a target
            body["features"][0]["success_criteria"] = ["98% of scans pass on the first try"]
        return json.dumps(body)

    bifrost = Router(features=features)
    run(g, bifrost)
    retried = [r for r in bifrost.asked(FEATURES_HEAD) if len(r["messages"]) > 2]
    assert (
        "features.0.success_criteria.0: UNGROUNDED_NUMBER 98%"
        in retried[0]["messages"][-1]["content"]
    )
    [v] = g.versions()
    assert "98%" not in json.dumps(v.structured)


def test_staged_t03_settings_accept_staged() -> None:
    assert settings(sow_generation_mode="staged").sow_generation_mode == "staged"


# --- B: the masters a SOW reads ---------------------------------------------------------------


MASTERS = "\n".join(
    json.dumps(line)
    for line in (
        {
            "entry_id": "e1",
            "master_type": "RULES",
            "node_id": "RULE-BOM",
            "stable_id": "RULE-BOM",
            "node_type": "RULE",
            "parent_id": None,
            "version": 2,
            "payload": "{'rule': 'BOM must exist', 'note': None, 'tags': []}",
        },
        {"entry_id": "e2", "master_type": "FILETYPE", "node_id": "FT-PDF", "payload": "{}"},
        {"entry_id": "e3", "master_type": "TOOLING", "node_id": "T-1", "payload": {"name": "CAT"}},
    )
)


def test_sow_masters_drop_file_types_and_bookkeeping_and_keep_rule_ids() -> None:
    slim = sow_masters(MASTERS)
    lines = [json.loads(line) for line in slim.splitlines()]
    assert [n["node_id"] for n in lines] == ["RULE-BOM", "T-1"]  # no FILETYPE
    assert all(not {"entry_id", "version", "parent_id", "stable_id"} & n.keys() for n in lines)
    assert lines[0]["payload"] == {"rule": "BOM must exist"}  # a Python-literal payload, emptied
    assert rule_ids_of(slim) == rule_ids_of(MASTERS) == frozenset({"RULE-BOM"})
    assert len(slim) < len(MASTERS)


def test_sow_masters_keep_a_line_that_is_not_json() -> None:
    assert sow_masters("not json\n\n") == "not json"


# --- grounding: no number or role the documents do not state --------------------------------------


def test_grounding_t01_an_invented_target_and_role_are_named_with_their_codes() -> None:
    blocks = {
        "chunks": "[chunk c1 doc=d line=1]\nThe QA Manager approves setup. Sampling per IS 2500 "
        "Part 1, AQL 2.5 on 2.7KW cables.",
        "entities": "[entity e1 doc=d line=1] role: Production Manager",
    }
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    data["overview"]["objective"] = "Raise efficiency from 85% to 98% on the 2.7KW line."
    data["rules_constraints"]["constraints"] = ["Sampling per IS 2500 Part 1, AQL 2.5"]
    data["users_authority"]["roles"][0]["role"] = "QA Manager"
    data["users_authority"]["roles"][1]["role"] = "Quality Supervisor"
    doc = SowDocument.model_validate(data)
    errors = check_grounding(blocks)(doc)
    codes = [e.split(" (", 1)[0] for e in errors]
    assert "overview.objective: UNGROUNDED_NUMBER 85%" in codes
    assert "overview.objective: UNGROUNDED_NUMBER 98%" in codes
    assert not any("constraints" in c for c in codes)  # 2500, 1, 2.5 are in the passage
    assert "users_authority.roles.1.role: UNGROUNDED_ROLE" in codes
    assert not any("roles.0" in c for c in codes)  # QA Manager is named
    assert all("approves setup" not in e for e in errors)  # codes only, never document text


def test_grounding_t02_numbers_are_matched_as_numbers() -> None:
    assert numbers_in("2.70 and 095% but not C36 or c12, 1,5") == {"2.7", "95%", "1.5"}
