"""E5.3 OKF bundle: build, validate, write, READY (a fake Cognee with its graph shape, SQLite)."""

import hashlib
import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import jsonschema
import pytest
from knowledge_db import TENANT, World, versions
from sbam_api.core.conventions import ApiError
from sbam_api.knowledge.service import read_okf_part
from sbam_api.storage.base import Kind, StorageScope
from sbam_contracts.knowledge import CoverageEntry, GraphEdge, GraphNode, SourceStatus
from sbam_contracts.okf import PARTS, BundleCoverage, BundleManifest, CoverageStatus, PartRef
from sbam_workers.knowledge import okf
from temporalio.exceptions import ApplicationError

SCHEMAS = Path(__file__).resolve().parents[2] / "contracts" / "schemas" / "okf"
PART_SCHEMA = {
    "entities.jsonl": "entity",
    "relations.jsonl": "relation",
    "chunks.jsonl": "chunk",
    "coverage.json": "coverage",
}


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    yield World(tmp_path)


def manifest_of(w: World, version: uuid.UUID) -> tuple[BundleManifest, dict[str, bytes], bytes]:
    [row] = [v for v in versions(w.sessions, w.project) if v.id == version]
    assert row.okf_bundle_key is not None
    bundle = w.storage.get(row.okf_bundle_key, verify=True)
    head = BundleManifest.model_validate_json(bundle)
    parts = {name: w.storage.get(ref.storage_key, verify=True) for name, ref in head.parts.items()}
    return head, parts, bundle


def coverage_of(parts: dict[str, bytes]) -> BundleCoverage:
    return BundleCoverage.model_validate_json(parts["coverage.json"])


def rows(data: bytes) -> list[dict[str, Any]]:
    return [json.loads(x) for x in data.decode("utf-8").splitlines()]


def test_e5_3_t01_valid_bundle_six_parts_schema_valid_ready(w: World) -> None:
    w.docs("Supplier Mouser quoted ZEBRA-7731.", "BOM for PCBA by Acme.", "SOP for Soldering.")
    kv = w.build_all(w.run_input())
    [row] = versions(w.sessions, w.project)
    assert row.state == "READY"
    head, parts, bundle = manifest_of(w, kv)
    assert set(parts) == set(PARTS) and len(parts) + 1 == 6  # five parts + bundle.json
    assert row.okf_sha256 == hashlib.sha256(bundle).hexdigest()
    jsonschema.validate(
        json.loads(bundle), json.loads((SCHEMAS / "bundle.schema.json").read_text())
    )
    for name, stem in PART_SCHEMA.items():
        schema = json.loads((SCHEMAS / f"{stem}.schema.json").read_text())
        for record in rows(parts[name]):
            jsonschema.validate(record, schema)
    for name, ref in head.parts.items():
        assert ref.sha256 == hashlib.sha256(parts[name]).hexdigest()
    assert (head.id, head.knowledge_version, head.workflow_id) == (kv, 1, None)
    assert len(head.sources) == 3


def test_e5_3_t02_full_text_preserved_byte_for_byte(w: World) -> None:
    table = "| Part | Qty |\n|---|---|\n| Résistance 10kΩ | 500 |\n"
    text = "# Spec ZEBRA-7731\n\n" + "مرحبا بالعالم — 日本語のテキスト. " * 40000 + "\n\n" + table
    blocks = [
        {"type": "heading", "text": "# Spec ZEBRA-7731", "page": 1},
        {"type": "paragraph", "text": "مرحبا بالعالم", "page": 1},
        {"type": "table", "text": "| Part | Qty |", "sheet": "BOM", "cell": "A1"},
    ]
    assert len(text.encode()) > 2_000_000
    [dv] = w.docs(text, blocks=blocks)
    kv = w.build_all(w.run_input())
    _, parts, _ = manifest_of(w, kv)
    chunks = [c for c in rows(parts["chunks.jsonl"]) if c["document_version_id"] == str(dv)]
    joined = "".join(c["text"] for c in chunks)
    assert hashlib.sha256(joined.encode()).digest() == hashlib.sha256(text.encode()).digest()
    assert [c["location"].get("page") for c in chunks][:2] == [1, 1]
    assert chunks[2]["location"]["sheet"] == "BOM"


def test_e5_3_t03_coverage_lists_every_document_with_the_failed_one(w: World) -> None:
    docs = w.docs("Mouser A", "Arrow B", "broken C", "Digikey D", "plain text only")
    w.cognee.refuse.add(str(docs[2]))
    kv = w.build_all(w.run_input())
    _, parts, _ = manifest_of(w, kv)
    status = {d.document_version_id: d for d in coverage_of(parts).documents}
    assert set(status) == set(docs)
    assert status[docs[2]].status is CoverageStatus.FAILED and status[docs[2]].reason
    assert status[docs[4]].status is CoverageStatus.CHUNKS_ONLY  # no entity, still covered
    assert {status[d].status for d in (docs[0], docs[1], docs[3])} == {CoverageStatus.COVERED}


def bundle_for(parts: dict[str, bytes], docs: list[okf.Doc]) -> bytes:
    refs = {
        n: PartRef(storage_key=f"t/p/okf/{okf.sha256(b)}", sha256=okf.sha256(b))
        for n, b in parts.items()
    }
    return okf.manifest(
        version_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        number=1,
        docs=docs,
        parts=refs,
        snapshot_id=None,
        masters_sha256=okf.sha256(b""),
    )


def small() -> tuple[okf.Doc, list[CoverageEntry], list[GraphNode], list[GraphEdge]]:
    dvid = uuid.uuid4()
    text = "Mouser ships Resistors."
    doc = okf.Doc(dvid, text, hashlib.sha256(text.encode()).hexdigest())
    outcomes = [CoverageEntry(document_version_id=dvid, status=SourceStatus.ADDED)]
    nodes = [
        GraphNode(id="d", type="TextDocument", name=f"{dvid}_{'0' * 64}"),
        GraphNode(id="c", type="DocumentChunk"),
        GraphNode(id="e1", type="Entity", name="Mouser"),
        GraphNode(id="e2", type="Entity", name="Resistors"),
    ]
    edges = [
        GraphEdge(source="c", target="d", label="is_part_of"),
        GraphEdge(source="c", target="e1", label="contains"),
        GraphEdge(source="c", target="e2", label="contains"),
        GraphEdge(source="e1", target="e2", label="ships"),
    ]
    return doc, outcomes, nodes, edges


def test_e5_3_t04_dangling_relation_is_bundle_invalid() -> None:
    doc, outcomes, nodes, edges = small()
    built = okf.build_parts([doc], outcomes, nodes, edges, b"")
    lines = rows(built.parts["relations.jsonl"])
    lines[0]["to"] = "missing-entity"
    built.parts["relations.jsonl"] = b"".join(json.dumps(x).encode() + b"\n" for x in lines)
    problems = okf.validate(
        bundle_for(built.parts, [doc]), built.parts, [doc], {doc.document_version_id}
    )
    assert f"DANGLING_RELATION {lines[0]['id']}" in problems


def test_e5_3_t05_every_source_ref_resolves_to_text_with_the_entity(w: World) -> None:
    blocks = [
        {"type": "paragraph", "text": "Supplier Mouser quoted ZEBRA-7731.", "page": 1},
        {"type": "paragraph", "text": "Acme needs Soldering.", "page": 2},
    ]
    w.docs("Supplier Mouser quoted ZEBRA-7731. Acme needs Soldering.", blocks=blocks)
    kv = w.build_all(w.run_input())
    _, parts, _ = manifest_of(w, kv)
    chunks = {c["id"]: c for c in rows(parts["chunks.jsonl"])}
    entities = rows(parts["entities.jsonl"])
    assert entities
    for entity in entities[:20]:
        for ref in entity["source_refs"]:
            chunk = chunks[ref["chunk_id"]]
            assert chunk["document_version_id"] == ref["document_version_id"]
            assert entity["name"].casefold() in chunk["text"].casefold()
            assert ref["location"]["page"] in (1, 2)


def test_e5_3_t06_tampered_part_is_refused_with_hash_mismatch(
    w: World, caplog: pytest.LogCaptureFixture
) -> None:
    w.docs("Mouser")
    kv = w.build_all(w.run_input())
    head, _, _ = manifest_of(w, kv)
    key = head.parts["chunks.jsonl"].storage_key
    path = Path(w.storage.root) / key
    data = bytearray(path.read_bytes())
    data[0] ^= 1
    path.chmod(0o644)  # stored objects are read-only
    path.write_bytes(bytes(data))
    with pytest.raises(ApiError) as err:
        read_okf_part(w.storage, key)
    assert (err.value.status, err.value.code) == (409, "HASH_MISMATCH")
    assert any(getattr(r, "alert", None) == "okf_tampered" for r in caplog.records)


def test_e5_3_t07_zero_coverage_is_non_retryable_and_failed(w: World) -> None:
    doc, _, nodes, edges = small()
    failed = [
        CoverageEntry(document_version_id=doc.document_version_id, status=SourceStatus.FAILED)
    ]
    built = okf.build_parts([], failed, nodes, edges, b"")
    problems = okf.validate(bundle_for(built.parts, []), built.parts, [], {doc.document_version_id})
    assert okf.ZERO_COVERAGE in problems
    # through the activity: a version whose every document failed
    [one] = w.docs("Mouser")
    inp = w.run_input()
    kv = w.build(inp)
    with w.sessions() as s:
        from sbam_api.knowledge.models import KnowledgeSource

        for source in s.query(KnowledgeSource).filter_by(knowledge_version_id=kv):
            source.status = "FAILED"
        s.commit()
    with pytest.raises(ApplicationError) as err:
        w.bundle(inp, kv)
    assert err.value.type == "BundleInvalid" and err.value.non_retryable
    [row] = versions(w.sessions, w.project)
    assert (row.state, row.error_reason, row.okf_bundle_key) == ("FAILED", "BundleInvalid", None)
    assert one


def test_e5_3_t08_rebuilding_the_same_version_gives_the_same_bytes(w: World) -> None:
    w.docs("Mouser quoted ZEBRA-7731.", "Arrow quoted cables.")
    inp = w.run_input()
    kv = w.build(inp)
    snapshot = sorted(
        p.name for p in (Path(w.storage.root) / str(TENANT)).rglob("*") if p.is_file()
    )
    w.bundle(inp, kv)
    first = versions(w.sessions, w.project)[0].okf_sha256
    # the activity retried after a partial write: same parts, same keys, nothing duplicated
    with w.sessions() as s:
        from sbam_api.knowledge.models import KnowledgeVersion
        from sqlalchemy import update

        s.execute(update(KnowledgeVersion).values(state="BUILDING"))
        s.commit()
    files_before = sorted(p.name for p in Path(w.storage.root).rglob("*") if p.is_file())
    w.bundle(inp, kv)
    files_after = sorted(p.name for p in Path(w.storage.root).rglob("*") if p.is_file())
    assert versions(w.sessions, w.project)[0].okf_sha256 == first
    assert files_after == files_before and len(files_after) > len(snapshot)


def test_e5_3_t09_cross_project_reference_is_rejected() -> None:
    doc, outcomes, nodes, edges = small()
    stranger = uuid.uuid4()  # a document version of another project
    nodes += [
        GraphNode(id="d2", type="TextDocument", name=f"{stranger}_{'1' * 64}"),
        GraphNode(id="c2", type="DocumentChunk"),
        GraphNode(id="e3", type="Entity", name="Secret"),
    ]
    edges += [
        GraphEdge(source="c2", target="d2", label="is_part_of"),
        GraphEdge(source="c2", target="e3", label="contains"),
    ]
    built = okf.build_parts([doc], outcomes, nodes, edges, b"")
    assert f"CROSS_PROJECT_REF {stranger}" in built.coverage.warnings
    ids = [e["id"] for e in rows(built.parts["entities.jsonl"])]
    assert "e3" not in ids and built.coverage.dropped_entities == 1
    assert str(stranger) not in built.parts["chunks.jsonl"].decode()


def test_e5_3_document_without_doc_json_is_one_document_chunk() -> None:
    doc = okf.Doc(uuid.uuid4(), "plain", hashlib.sha256(b"plain").hexdigest())
    chunks, warnings = okf.build_chunks(doc)
    assert [(c.text, c.location.scope) for c in chunks] == [("plain", "document")]
    assert warnings == []


def test_e5_3_ocr_unreadable_block_is_flagged() -> None:
    text = "page one\n\n[unreadable]"
    doc = okf.Doc(
        uuid.uuid4(),
        text,
        hashlib.sha256(text.encode()).hexdigest(),
        [
            {"text": "page one", "page": 1},
            {"text": "[unreadable]", "page": 2, "ocr": "llm", "unreadable": True},
        ],
    )
    chunks, _ = okf.build_chunks(doc)
    assert (chunks[1].ocr, chunks[1].unreadable) == ("llm", True)
    assert "".join(c.text for c in chunks) == text


def test_e5_3_ready_version_is_returned_as_it_is(w: World) -> None:
    w.docs("Mouser")
    inp = w.run_input()
    kv = w.build_all(inp)
    assert w.bundle(inp, kv) == kv  # a retry after READY: nothing rewritten
    assert w.cognee.calls.count("graph") == 2  # build_knowledge's count + the first bundle only


def test_e5_3_storage_keys_are_content_addressed_under_okf(w: World) -> None:
    w.docs("Mouser")
    kv = w.build_all(w.run_input())
    head, parts, _ = manifest_of(w, kv)
    where = StorageScope(TENANT, w.project)
    for name, ref in head.parts.items():
        assert ref.storage_key == where.key(Kind.OKF, hashlib.sha256(parts[name]).hexdigest())


def test_e5_3_identical_copy_without_entities_names_the_copy_that_has_them() -> None:
    doc, outcomes, nodes, edges = small()
    copy = okf.Doc(
        uuid.uuid4(), doc.text, doc.sha256
    )  # same bytes, e.g. a PDF and its email attachment
    outcomes.append(
        CoverageEntry(document_version_id=copy.document_version_id, status=SourceStatus.ADDED)
    )
    built = okf.build_parts([doc, copy], outcomes, nodes, edges, b"")
    by_id = {d.document_version_id: d for d in built.coverage.documents}
    assert by_id[doc.document_version_id].reason is None
    assert by_id[copy.document_version_id].entities == 0
    assert by_id[copy.document_version_id].reason == f"DUPLICATE_OF {doc.document_version_id}"


def test_e5_3_empty_text_table_block_does_not_collapse_the_chunks() -> None:
    text = "# Routing\n\n| Op | Time |\n| --- | --- |\n| Cut | 5 |\n# Packing\n\nBox it.\n"
    blocks = [
        {"type": "heading", "text": "# Routing"},
        {"type": "table", "text": ""},  # the table itself; its rows are the blocks after it
        {"type": "row", "text": "| Op | Time |"},
        {"type": "row", "text": "| Cut | 5 |"},
        {"type": "heading", "text": "# Packing"},
        {"type": "paragraph", "text": "Box it."},
    ]
    doc = okf.Doc(uuid.uuid4(), text, hashlib.sha256(text.encode()).hexdigest(), blocks)
    chunks, warnings = okf.build_chunks(doc)
    assert warnings == [] and len(chunks) == 2  # one per heading section, not one fallback chunk
    assert "".join(c.text for c in chunks) == text


def test_e5_3_empty_text_table_block_never_heads_a_chunk_or_lends_its_location() -> None:
    """With prose grouping an empty block no longer makes an extra chunk, so the old count check
    cannot see it. It must still be skipped: kept, it would head the page-2 chunk and give it the
    table block's location (no line) instead of the first row's."""
    text = "intro\n| Op |\n| Cut |\n"
    blocks = [
        {"type": "paragraph", "text": "intro", "page": 1, "line": 1},
        {"type": "table", "text": "", "page": 2},  # no text, no line
        {"type": "row", "text": "| Op |", "page": 2, "line": 7},
        {"type": "row", "text": "| Cut |", "page": 2, "line": 8},
    ]
    doc = okf.Doc(uuid.uuid4(), text, hashlib.sha256(text.encode()).hexdigest(), blocks)
    chunks, warnings = okf.build_chunks(doc)
    assert warnings == [] and len(chunks) == 2
    assert (chunks[1].location.page, chunks[1].location.line) == (2, 7)
    assert "".join(c.text for c in chunks) == text


def _prose_doc(blocks: list[dict[str, object]]) -> okf.Doc:
    text = "".join(str(b["text"]) + "\n" for b in blocks)
    return okf.Doc(uuid.uuid4(), text, hashlib.sha256(text.encode()).hexdigest(), blocks)


def test_prose_one_line_blocks_are_grouped_not_one_chunk_per_line() -> None:
    blocks: list[dict[str, object]] = [
        {"type": "paragraph", "text": f"Line {n} of the RFQ.", "page": 1} for n in range(100)
    ]
    doc = _prose_doc(blocks)
    chunks, warnings = okf.build_chunks(doc)
    assert warnings == [] and 1 < len(chunks) < 10
    assert "".join(c.text for c in chunks) == doc.text
    assert max(len(c.text) for c in chunks) <= okf.TEXT_CHUNK_CHARS + 40


def test_prose_chunks_break_at_headings_pages_and_ocr_state() -> None:
    blocks: list[dict[str, object]] = [
        {"type": "paragraph", "text": "a", "page": 1},
        {"type": "paragraph", "text": "b", "page": 1},
        {"type": "paragraph", "text": "c", "page": 2},  # page change
        {"type": "heading", "text": "# H", "page": 2},  # heading
        {"type": "paragraph", "text": "d", "page": 2, "ocr": 0.5},  # ocr state change
    ]
    chunks, _ = okf.build_chunks(_prose_doc(blocks))
    assert [c.text for c in chunks] == ["a\nb\n", "c\n", "# H\n", "d\n"]


def test_prose_does_not_merge_cells_with_text() -> None:
    blocks: list[dict[str, object]] = [
        {"type": "paragraph", "text": "intro", "sheet": "S"},
        {"type": "cell", "text": "x", "sheet": "S", "cell": "A1"},
    ]
    chunks, _ = okf.build_chunks(_prose_doc(blocks))
    assert len(chunks) == 2


def test_e5_3_spreadsheet_cells_are_grouped_into_chunks_not_one_per_cell() -> None:
    cells = [f"c{n}" for n in range(1000)]
    text = "| " + " | ".join(cells) + " |\n"
    blocks = [
        {"type": "cell", "text": c, "sheet": "S", "cell": f"A{n}"} for n, c in enumerate(cells)
    ]
    doc = okf.Doc(uuid.uuid4(), text, hashlib.sha256(text.encode()).hexdigest(), blocks)
    chunks, warnings = okf.build_chunks(doc)
    assert warnings == [] and 1 < len(chunks) < 20
    assert "".join(c.text for c in chunks) == text
    assert chunks[1].location.cell is not None and chunks[1].location.sheet == "S"


def test_e5_3_multiline_and_escaped_cells_keep_the_spreadsheet_chunked() -> None:
    """A PFMEA cell like "a. wrong part\\nb. wrong qty" is one line in the doc.md table; it must
    not make the whole workbook one chunk (that chunk was too big to embed for the SOW)."""
    from sbam_contracts.documents import Table
    from sbam_workers.ingest.loaders import xlsx

    rows = [
        [f"OPN {n}0", f"a. failure {n}\nb. cause {n} | note", f"path\\{n}"] for n in range(1, 200)
    ]
    table = Table(header=["Op", "Failure", "Ref"], rows=rows, sheet="PFMEA", range="A1:C200")
    text = "".join(xlsx._markdown([table]))
    blocks = [b.model_dump(mode="json") for b in xlsx._blocks([table])]
    doc = okf.Doc(uuid.uuid4(), text, hashlib.sha256(text.encode()).hexdigest(), blocks)
    chunks, warnings = okf.build_chunks(doc)
    assert warnings == []
    assert len(chunks) > 10
    assert "".join(c.text for c in chunks) == text
    assert max(len(c.text) for c in chunks) < 2 * okf.CELL_CHUNK_CHARS
    assert chunks[1].location.sheet == "PFMEA" and chunks[1].location.cell is not None


def test_e5_3_anchor_check_names_the_identifiers_the_graph_missed() -> None:
    text = "RFQ NSA-RFQ-2026-0418 asks for UBR11758 ten times: UBR11758 UBR11758. Also UBR99999."
    doc = okf.Doc(uuid.uuid4(), text, hashlib.sha256(text.encode()).hexdigest())
    check = okf.anchor_check([doc], ["UBR11758 V9.1", "nsa-rfq-2026-0418", "rfq"])
    assert (check.total, check.found, check.missing) == (3, 2, ["UBR99999"])


def test_e5_3_anchor_check_on_a_document_without_identifiers_is_empty() -> None:
    doc = okf.Doc(uuid.uuid4(), "Plain words only", "0" * 64)
    check = okf.anchor_check([doc], [])
    assert (check.total, check.found, check.missing) == (0, 0, [])


def test_e5_3_anchor_check_stays_fast_on_hostile_text() -> None:
    """A lookahead regex here was quadratic on `A-A-A-...`: a 40 KB upload hung the bundle step."""
    import time

    for text in ("A-" * 1_000_000, "A" * 2_000_000, "1-" * 1_000_000, "-" * 2_000_000):
        doc = okf.Doc(uuid.uuid4(), text, "0" * 64)
        began = time.monotonic()
        okf.anchor_check([doc], [])
        assert time.monotonic() - began < 2


def test_pieces_are_the_blocks_of_each_chunk_in_order_and_tile_it() -> None:
    blocks: list[dict[str, object]] = [
        {"type": "paragraph", "text": f"Line {n} of the RFQ.", "page": 1, "line": n + 1}
        for n in range(100)
    ]
    doc = _prose_doc(blocks)
    chunks, warnings, pieces = okf.build_chunks_with_pieces(doc)
    assert warnings == [] and len(pieces) == len(chunks) and len(chunks) > 1
    for chunk, parts in zip(chunks, pieces, strict=True):
        assert "".join(p.text for p in parts) == chunk.text  # the blocks tile the chunk
        assert parts[0].location == chunk.location  # the chunk's location is its first block's
        lines = [p.location.line for p in parts]
        assert all(line is not None for line in lines)
        assert lines == sorted(cast(list[int], lines))
    assert [c.text for c in okf.build_chunks(doc)[0]] == [c.text for c in chunks]  # same chunks


def test_pieces_of_the_document_scope_fallback_is_the_whole_text() -> None:
    doc = okf.Doc(uuid.uuid4(), "no blocks at all", "0" * 64, [])
    chunks, _, pieces = okf.build_chunks_with_pieces(doc)
    assert len(chunks) == 1 and [p.text for p in pieces[0]] == ["no blocks at all"]
