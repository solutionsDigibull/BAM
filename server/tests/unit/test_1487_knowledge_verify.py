"""#1487: `verify_version` asks the model (`sbam-verify`) for question/answer pairs from a readable
knowledge version's graph and stores them on the version. A version that cannot be read asks
nothing; a refused or never-valid answer, or an empty graph, is stored as FAILED with a code.
"""

import asyncio
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from knowledge_db import TENANT, World
from sbam_api.core.ids import uuid7
from sbam_api.knowledge.graph import Loaded
from sbam_api.knowledge.models import KnowledgeVersion
from sbam_api.projects.models import Project
from sbam_contracts.knowledge import KnowledgeVerifyAnswer, VerifyPair
from sbam_contracts.okf import Location, OkfChunk, OkfEntity, OkfRelation, SourceRef
from sbam_contracts.pipeline import StageRef
from sbam_workers.knowledge.verify import (
    ALIAS,
    EMPTY_GRAPH,
    KNOWLEDGE_NOT_READY,
    MAX_ENTITIES,
    PROMPT,
    VerifyDeps,
    render_entities,
    render_passages,
    verify_version,
)
from sbam_workers.llm.client import LlmRequestRejected, LlmResult
from sbam_workers.llm.store import LlmScope
from temporalio.exceptions import ApplicationError

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
DOC = uuid.uuid4()
PAIRS = [VerifyPair(question=f"Q{n}?", answer=f"A{n}.") for n in range(1, 6)]


class FakeAsker:
    """Answers `pairs`, or raises `error`; records what it was asked."""

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def run(
        self,
        alias: str,
        prompt_id: str,
        output_type: type[KnowledgeVerifyAnswer],
        context: Mapping[str, str],
        scope: LlmScope,
        **kwargs: Any,
    ) -> LlmResult[KnowledgeVerifyAnswer]:
        self.calls.append({"alias": alias, "prompt": prompt_id, "context": dict(context)})
        if self.error is not None:
            raise self.error
        answer = KnowledgeVerifyAnswer(pairs=PAIRS)
        return LlmResult(output=answer, llm_call_id=uuid.uuid4(), trace_id="t", attempts=1)


def ref_(n: int) -> SourceRef:
    return SourceRef(document_version_id=DOC, chunk_id=f"{DOC}#c{n}", location=Location(line=n))


def bundle(entities: int = 3, chunks: tuple[str, ...] = ("Press 1 runs Line 1.",)) -> Loaded:
    ents = [
        OkfEntity(id=f"e{n}", type="Machine", name=f"Press {n}", source_refs=[ref_(n)])
        for n in range(1, entities + 1)
    ]
    rels = (
        [
            OkfRelation.model_validate(
                {"id": "r1", "type": "FEEDS", "from": "e1", "to": "e2", "source_refs": [ref_(1)]}
            )
        ]
        if entities >= 2
        else []
    )
    degree = {"e1": 1, "e2": 1} if rels else {}
    chunk_map = {
        f"{DOC}#c{n}": OkfChunk(
            id=f"{DOC}#c{n}", document_version_id=DOC, location=Location(line=n), text=text
        )
        for n, text in enumerate(chunks)
    }
    return Loaded(
        entities=ents,
        by_id={e.id: e for e in ents},
        relations=rels,
        chunks=chunk_map,
        degree=degree,
        neighbours={},
        parts={},
    )


@pytest.fixture
def w(tmp_path: Path) -> World:
    return World(tmp_path)


def version(w: World, state: str = "READY", key: str | None = "okf/bundle.json") -> uuid.UUID:
    with w.sessions() as s:
        row = KnowledgeVersion(
            id=uuid7(),
            tenant_id=TENANT,
            project_id=w.project,
            version=1,
            run_id=uuid7(),
            cognee_dataset=f"sbam_{TENANT}_{w.project}",
            coverage={},
            state=state,
            okf_bundle_key=key,
        )
        s.add(row)
        project = s.get(Project, w.project)
        assert project is not None
        project.goal = "Plan the press line"
        s.commit()
        return row.id


def scope() -> LlmScope:
    return LlmScope(uuid.uuid4(), uuid.uuid4(), "c", "wf", "1")


def run(w: World, kv: uuid.UUID, asker: FakeAsker, loaded: Loaded | None = None) -> Any:
    deps = VerifyDeps(
        sessions=w.sessions, asker=asker, loader=lambda _row: loaded or bundle(), clock=lambda: NOW
    )
    inp = StageRef(**w.run_input().model_dump(), ref_id=kv)
    return asyncio.run(verify_version(deps, inp, scope()))


def stored(w: World, kv: uuid.UUID) -> dict[str, Any] | None:
    with w.sessions() as s:
        row = s.get(KnowledgeVersion, kv)
        assert row is not None
        return dict(row.verification) if row.verification else None


def test_1487_t10_a_ready_version_gets_five_pairs_stored(w: World) -> None:
    kv = version(w)
    asker = FakeAsker()
    result = run(w, kv, asker)
    assert result.state == "READY" and len(result.pairs) == 5
    [call] = asker.calls
    assert (call["alias"], call["prompt"]) == (ALIAS, PROMPT)
    assert call["context"]["goal"] == "Plan the press line"
    assert "Machine: Press 1" in call["context"]["entities"]
    assert "-[FEEDS]-> Press 2" in call["context"]["entities"]
    assert "Press 1 runs Line 1." in call["context"]["passages"]
    saved = stored(w, kv)
    assert saved is not None and saved["state"] == "READY"
    assert [p["question"] for p in saved["pairs"]] == [p.question for p in PAIRS]


@pytest.mark.parametrize(("state", "key"), [("BUILDING", None), ("FAILED", None), ("READY", None)])
def test_1487_t11_an_unreadable_version_asks_nothing(w: World, state: str, key: str | None) -> None:
    kv = version(w, state, key)
    asker = FakeAsker()
    with pytest.raises(ApplicationError) as err:
        run(w, kv, asker)
    assert err.value.type == KNOWLEDGE_NOT_READY and err.value.non_retryable
    assert asker.calls == [] and stored(w, kv) is None


def test_1487_t12_a_refused_answer_is_stored_as_failed(w: World) -> None:
    kv = version(w)
    result = run(w, kv, FakeAsker(error=LlmRequestRejected("no")))
    assert result.state == "FAILED" and result.error == "LlmRequestRejected"
    assert stored(w, kv) == {
        "state": "FAILED",
        "pairs": [],
        "error": "LlmRequestRejected",
        "generated_at": "2026-12-09T10:00:00Z",
    }


def test_1487_t13_an_empty_graph_asks_nothing_and_says_so(w: World) -> None:
    kv = version(w)
    asker = FakeAsker()
    result = run(w, kv, asker, bundle(entities=0, chunks=("   ",)))
    assert result.state == "FAILED" and result.error == EMPTY_GRAPH
    assert asker.calls == []


def test_1487_t14_context_is_capped_and_most_connected_first() -> None:
    loaded = bundle(entities=MAX_ENTITIES + 10, chunks=tuple("x" * 5000 for _ in range(10)))
    entities = render_entities(loaded)
    assert entities.count("Machine: ") == MAX_ENTITIES
    assert entities.startswith("Machine: Press 1")  # degree 1 beats degree 0
    passages = render_passages(loaded)
    pieces = passages.split("\n\n---\n\n")
    assert [len(p) for p in pieces] == [1_500] * 8  # each capped, 12 000 characters in all
