"""#884: per-document map/reduce SOW generation (`SOW_GENERATION_MODE=map_reduce`).

The same world as test_sow_generate.py (a real OKF bundle, SQLite) with a fake Bifrost that answers
a digest call from the document it is shown and a reduce call from the digests it is shown. No real
model. The citation rule (ADR 0001, ADR 0008): the reduce answer is checked against the original
documents, never against the digests.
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
from sbam_api.llm.models import LlmCall
from sbam_contracts.sow import Citation, DigestPoint, DocumentDigest, SowDocument
from sbam_workers.sow import generate
from sbam_workers.sow.context import build_context
from sbam_workers.sow.generate import SowDeps, generate_version
from sbam_workers.sow.mapreduce import check_digest, documents_of
from sqlalchemy import select
from temporalio.exceptions import ApplicationError
from test_sow_generate import DOCS, FIXTURE, Gen, fake_embed

DIGEST_HEAD = "You digest ONE document"


def sow_citing(ref: str, doc: str) -> str:
    """The MS01.1 SOW with one citation everywhere (a wrong location: SBAM copies the real one)."""
    cite = {"okf_ref_id": ref, "document_version_id": doc, "location": {"page": 99}}
    body = json.loads(FIXTURE.read_text(encoding="utf-8"))
    body["rules_constraints"]["rule_refs"] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "citations" in node:
                node["citations"] = [copy.deepcopy(cite)]
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(body)
    return json.dumps(body)


def digest_of(user: str) -> str:
    """One point per chunk shown, citing it (the first line of its text as the fact)."""
    found = re.findall(r"\[chunk (\S+) doc=(\S+) [^\]]*\]\n([^\n]*)", user)
    return json.dumps(
        {
            "document_version_id": found[0][1],
            "points": [{"text": text, "okf_ref_ids": [ref]} for ref, _, text in found],
        }
    )


def reduce_of(user: str) -> str:
    doc = re.search(r"\[document (\S+)\]", user)
    ref = re.search(r"\[(r\d+)[ ;\]]", user)
    assert doc and ref, user
    return sow_citing(ref.group(1), doc.group(1))


class Router(FakeBifrost):
    """Answers each request by its prompt: `digest` and `reduce` get the user message."""

    def __init__(
        self,
        digest: Callable[[str], str] = digest_of,
        reduce: Callable[[str], str] = reduce_of,
    ) -> None:
        super().__init__([])
        self.digest, self.reduce = digest, reduce

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        text = self.digest(user) if system.startswith(DIGEST_HEAD) else self.reduce(user)
        return httpx.Response(200, json=completion(text))

    @property
    def digests(self) -> list[dict[str, Any]]:
        return [r for r in self.requests if r["messages"][0]["content"].startswith(DIGEST_HEAD)]

    @property
    def reduces(self) -> list[dict[str, Any]]:
        return [r for r in self.requests if not r["messages"][0]["content"].startswith(DIGEST_HEAD)]


@pytest.fixture
def g(tmp_path: Path) -> Iterator[Gen]:
    yield Gen(World(tmp_path))


def deps(g: Gen, bifrost: FakeBifrost, mode: str = "map_reduce") -> SowDeps:
    return dataclasses.replace(g.deps(bifrost), mode=mode)


def run(
    g: Gen, bifrost: FakeBifrost, *, again: bool = False, mode: str = "map_reduce"
) -> uuid.UUID:
    """A generation run; `again` is a new run of the same knowledge version (new run id, new
    activity), as a Regenerate or a later pipeline run would be."""
    ref, sc = g.ref, g.scope()
    if again:
        ref = ref.model_copy(update={"run_id": uuid.uuid4()})
        sc = dataclasses.replace(sc, activity_id="act-2")
    return asyncio.run(generate_version(deps(g, bifrost, mode), ref, sc))


def test_884_t01_map_reduce_gives_a_valid_sow_cited_to_the_original_documents(g: Gen) -> None:
    bifrost = Router()
    version_id = run(g, bifrost)
    [v] = g.versions()
    assert (v.id, v.state) == (version_id, "GENERATED")
    doc = SowDocument.model_validate(v.structured)
    chunks = {c.id: c for c in g.bundle().chunks}
    # one map call per document, then one reduce call; the model's short ref became an OKF id
    assert len(bifrost.digests) == len(DOCS) and len(bifrost.reduces) == 1
    for c in doc.overview.citations:
        assert isinstance(c, Citation)  # generated SOWs carry model citations only
        assert c.okf_ref_id in chunks and c.document_version_id == (
            chunks[c.okf_ref_id].document_version_id
        )
        real = chunks[c.okf_ref_id].location.model_dump(exclude={"scope"}, exclude_none=True)
        assert c.location.model_dump(exclude_none=True) == (real or {"line": 1})


def test_884_t02_every_call_is_recorded_and_the_version_points_at_the_reduce_call(g: Gen) -> None:
    run(g, Router())
    [v] = g.versions()
    with g.w.sessions() as session:
        rows = list(session.scalars(select(LlmCall).order_by(LlmCall.created_at)))
        session.expunge_all()
    assert sorted(r.prompt_id for r in rows) == ["sow-digest"] * len(DOCS) + ["sow-reduce"]
    [reduce_row] = [r for r in rows if r.prompt_id == "sow-reduce"]
    assert v.llm_call_id == reduce_row.id and reduce_row.alias == "sbam-sow"
    extra = reduce_row.context_manifest["_extra"]
    assert extra["mode"] == "MAP_REDUCE" and extra["documents"] == len(DOCS)
    assert len(extra["digest_calls"]) == len(DOCS)  # provenance of each map call


def test_884_t03_the_reduce_call_receives_the_digests_not_the_documents(g: Gen) -> None:
    bifrost = Router()
    run(g, bifrost)
    [reduce] = bifrost.reduces
    user = reduce["messages"][1]["content"]
    assert user.count("[document ") == len(DOCS) and "[chunk " not in user
    assert "digests" in user and "masters" in user


def test_884_t04_a_changed_document_calls_the_map_step_for_that_document_only(
    g: Gen, monkeypatch: pytest.MonkeyPatch
) -> None:
    bifrost = Router()
    run(g, bifrost)
    assert len(bifrost.digests) == len(DOCS)
    real = generate._bundle

    def one_document_changed(d: SowDeps, inp: Any) -> Any:
        b = real(d, inp)
        chunks = list(b.chunks)
        chunks[1] = chunks[1].model_copy(update={"text": chunks[1].text + " Revised."})
        return dataclasses.replace(b, chunks=chunks)

    monkeypatch.setattr(generate, "_bundle", one_document_changed)
    run(g, bifrost, again=True)
    assert len(bifrost.digests) == len(DOCS) + 1  # the two unchanged documents were cache hits


def test_884_t05_an_unchanged_project_regenerates_from_the_cache(g: Gen) -> None:
    bifrost = Router()
    run(g, bifrost)
    posts = len(bifrost.requests)
    run(g, bifrost, again=True)
    assert len(bifrost.requests) == posts  # every map and the reduce call: derivative-cache hits


def test_884_t06_a_reduce_citing_a_ref_in_no_original_document_fails(g: Gen) -> None:
    """The integrity rule: whatever the digests said, a citation passes only if the original
    documents hold it."""
    bifrost = Router(reduce=lambda user: sow_citing("not-in-any-document", str(uuid.uuid4())))
    with pytest.raises(ApplicationError) as err:
        run(g, bifrost)
    assert err.value.type == "SchemaInvalidAfterRetries"
    [failed] = g.versions()
    assert failed.state == "GENERATION_FAILED" and failed.error_reason == "SCHEMA_INVALID"
    # re-asked with the code and nothing of the answer
    assert any("UNKNOWN_CITATION" in json.dumps(r["messages"]) for r in bifrost.reduces[1:])


def test_884_t06b_a_real_ref_no_digest_carried_is_refused_too(g: Gen) -> None:
    """A raw OKF id passes through `resolve`: an entity of the bundle exists in the documents, but
    the digests (which here cite chunks only) never carried it, so the reduce step never saw it and
    the check may not accept it either (ADR 0001, ADR 0008)."""
    entity = g.bundle().entities[0]
    doc = str(entity.source_refs[0].document_version_id)
    bifrost = Router(reduce=lambda user: sow_citing(entity.id, doc))
    with pytest.raises(ApplicationError) as err:
        run(g, bifrost)
    assert err.value.type == "SchemaInvalidAfterRetries"
    assert any("UNKNOWN_CITATION" in json.dumps(r["messages"]) for r in bifrost.reduces[1:])


def test_884_t07_a_digest_ref_is_refused_when_it_was_not_sent_for_that_document(g: Gen) -> None:
    by_doc = documents_of(g.bundle())
    (doc_a, bundle_a), (doc_b, _) = list(by_doc.items())[:2]
    context = asyncio.run(build_context(bundle_a, fake_embed, budget_tokens=100_000))
    own = bundle_a.chunks[0].id
    check = check_digest(context, doc_a)
    ok = DocumentDigest(
        document_version_id=doc_a, points=[DigestPoint(text="x", okf_ref_ids=[own])]
    )
    assert check(ok) == ()
    other = by_doc[doc_b].chunks[0].id  # a real chunk, of ANOTHER document
    bad = DocumentDigest(
        document_version_id=doc_a, points=[DigestPoint(text="x", okf_ref_ids=[other, "c999"])]
    )
    assert check(bad) == (
        f"points.0.okf_ref_ids: UNKNOWN_CITATION {other}",
        "points.0.okf_ref_ids: UNKNOWN_CITATION c999",
    )
    wrong_doc = DocumentDigest(
        document_version_id=doc_b, points=[DigestPoint(text="x", okf_ref_ids=[own])]
    )
    assert check(wrong_doc) == ("document_version_id: CITATION_DOCUMENT_MISMATCH",)


def test_884_t08_a_map_failure_ends_like_a_single_call_failure(g: Gen) -> None:
    bifrost = Router(digest=lambda user: json.dumps({"document_version_id": "nope", "points": []}))
    with pytest.raises(ApplicationError) as err:
        run(g, bifrost)
    assert err.value.type == "SchemaInvalidAfterRetries"
    [failed] = g.versions()
    assert failed.state == "GENERATION_FAILED" and failed.error_reason == "SCHEMA_INVALID"
    assert bifrost.reduces == []  # no reduce call over a failed map


def test_884_t09_single_is_the_default_and_still_one_call(g: Gen) -> None:
    assert settings().sow_generation_mode == "single"
    assert settings(sow_generation_mode="map_reduce").sow_generation_mode == "map_reduce"
    with pytest.raises(ValueError):
        settings(sow_generation_mode="both")
    bifrost = FakeBifrost([completion(g.answer())])
    asyncio.run(generate_version(g.deps(bifrost), g.ref, g.scope()))  # SowDeps' own default mode
    assert len(bifrost.requests) == 1
    assert bifrost.requests[0]["messages"][0]["content"].startswith("You are the SOW Generator")
