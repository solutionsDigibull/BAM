"""#884: golden case for the map (digest) and reduce steps, replayed without a model.

`server/evals/golden/sow-map-reduce.json` holds three synthetic documents, the digests the map step
should accept, and the answers the citation rules must refuse (a digest ref that was not sent for
its document; a reduce citation in no original document, or of a document the ref is not in).
Additive: not scored, no baseline, no spend.
"""

import asyncio
import json
import re
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from knowledge_db import World
from sbam_contracts.sow import DigestPoint, DocumentDigest
from sbam_workers.sow.context import build_context
from sbam_workers.sow.mapreduce import check_digest, documents_of
from temporalio.exceptions import ApplicationError
from test_884_sow_map_reduce import Router, digest_of, run, sow_citing
from test_sow_generate import GROUNDING_DOC, Gen, fake_embed

GOLDEN = json.loads(
    (Path(__file__).resolve().parents[2] / "evals" / "golden" / "sow-map-reduce.json").read_text(
        encoding="utf-8"
    )
)
DOCUMENTS: list[str] = GOLDEN["documents"]


@pytest.fixture
def g(tmp_path: Path) -> Iterator[Gen]:
    yield Gen(World(tmp_path), *DOCUMENTS, GROUNDING_DOC)


def golden_digest(user: str) -> str:
    """The golden digest of the document shown, citing the chunk ids this call was sent."""
    found = re.findall(r"\[chunk (\S+) doc=(\S+) [^\]]*\]\n([^\n]*)", user)
    for spec in GOLDEN["digests"]:
        if DOCUMENTS[spec["document"]].startswith(found[0][2].strip()[:30]):
            points = [
                {"text": p["text"], "okf_ref_ids": [found[p["chunk"]][0]]} for p in spec["points"]
            ]
            return json.dumps({"document_version_id": found[0][1], "points": points})
    return digest_of(user)  # the grounding document is not part of the golden case


def digest_checker(g: Gen) -> tuple[list[uuid.UUID], dict[uuid.UUID, Any], Any]:
    by_doc = documents_of(g.bundle())
    ids = list(by_doc)

    def check(index: int) -> Any:
        context = asyncio.run(build_context(by_doc[ids[index]], fake_embed, budget_tokens=100_000))
        return check_digest(context, ids[index])

    return ids, by_doc, check


def ref_of(by_doc: dict[uuid.UUID, Any], ids: list[uuid.UUID], ref: Any) -> str:
    return (
        str(ref) if isinstance(ref, str) else by_doc[ids[ref["document"]]].chunks[ref["chunk"]].id
    )


def test_884_g01_the_golden_digests_pass_the_map_check(g: Gen) -> None:
    ids, by_doc, check = digest_checker(g)
    for spec in GOLDEN["digests"]:
        own = by_doc[ids[spec["document"]]].chunks[0].id
        digest = DocumentDigest(
            document_version_id=ids[spec["document"]],
            points=[DigestPoint(text=p["text"], okf_ref_ids=[own]) for p in spec["points"]],
        )
        assert check(spec["document"])(digest) == (), spec


@pytest.mark.parametrize("case", GOLDEN["rejected_digests"], ids=lambda c: c["name"])
def test_884_g02_a_rejected_digest_is_refused_with_its_code(g: Gen, case: dict[str, Any]) -> None:
    ids, by_doc, check = digest_checker(g)
    refs = [ref_of(by_doc, ids, r) for r in case["refs"]]
    claimed = ids[case.get("claims_document", case["document"])]
    digest = DocumentDigest(
        document_version_id=claimed, points=[DigestPoint(text="x", okf_ref_ids=refs)]
    )
    errors = check(case["document"])(digest)
    assert errors and all(case["expect"] in e for e in errors), errors


def test_884_g03_the_reduce_step_receives_the_golden_digests(g: Gen) -> None:
    bifrost = Router(digest=golden_digest)
    run(g, bifrost)
    [reduce_request] = bifrost.reduces
    shown = str(reduce_request["messages"][1]["content"])
    for spec in GOLDEN["digests"]:
        for point in spec["points"]:
            assert point["text"] in shown, point
    assert len(bifrost.digests) == len(DOCUMENTS) + 1  # the three, and the grounding document


@pytest.mark.parametrize("case", GOLDEN["rejected_reduce"], ids=lambda c: c["name"])
def test_884_g04_a_rejected_reduce_answer_fails_with_its_code(g: Gen, case: dict[str, Any]) -> None:
    ids = list(documents_of(g.bundle()))
    doc = str(uuid.uuid4() if case["as_document"] is None else ids[case["as_document"]])
    bifrost = Router(digest=golden_digest, reduce=lambda user: sow_citing(case["cite"], doc))
    with pytest.raises(ApplicationError) as err:
        run(g, bifrost)
    assert err.value.type == "SchemaInvalidAfterRetries"
    assert any(case["expect"] in json.dumps(r["messages"]) for r in bifrost.reduces[1:])
