"""#1101 `ocr_master_document`: a scanned master document is read by the (fake) vision model on
SQLite and a temp-dir storage; pages are drawn by the real pdfium, as in test_ocr.py."""

import asyncio
from pathlib import Path

import pytest
from pdfs import make_pdf
from sbam_contracts.api import ErrorCode
from sbam_contracts.documents import OcrPage, ParseReport
from sbam_contracts.pipeline import IdsResult, StageRef
from sbam_workers.ingest import master_ocr
from sbam_workers.ingest.master_documents import parse_master_document_for
from sbam_workers.ingest.ocr import OcrDeps
from sbam_workers.llm.client import LlmRequestRejected
from temporalio.exceptions import ApplicationError
from test_master_document_parse import PROJECT, ZERO, Harness, docs
from test_ocr import RUN, FakeReader
from test_parsing import root  # noqa: F401 - the short-path fixture

LONG = "Costing standard line with the parts and the prices"


@pytest.fixture
def h(root: Path) -> Harness:  # noqa: F811 - the imported fixture
    return Harness(root)


def waiting(h: Harness, name: str, data: bytes, **row: object) -> StageRef:
    """A master document after `parse_master_document`: PARSING with pages listed for OCR."""
    ref = h.add(name, data, **row)  # type: ignore[arg-type]
    assert parse_master_document_for(h.deps, ref).ids == []
    assert h.row(ref).parse_status == "PARSING"
    return ref


def run_ocr(h: Harness, ref: StageRef, reader: FakeReader) -> IdsResult:
    deps = OcrDeps(h.sessions, h.storage, reader)
    return asyncio.run(master_ocr.ocr_master_document_for(deps, ref, RUN))


def report(h: Harness, ref: StageRef) -> ParseReport:
    return ParseReport.model_validate(h.row(ref).parse_report)


def test_mdocr_t01_scanned_master_document_is_ocr_parsed(h: Harness) -> None:
    ref = waiting(h, "costing.pdf", make_pdf(["", ""]))
    text_pass = h.row(ref).derived_json_key
    reader = FakeReader()
    assert run_ocr(h, ref, reader) == IdsResult(ids=[ref.ref_id])
    row = h.row(ref)
    assert (row.parse_status, row.parse_code) == ("PARSED", None)
    md, doc = h.derived(ref)
    assert "Text of page 1." in md and "Text of page 2." in md
    assert [(b.page, b.ocr) for b in doc.blocks] == [(1, "llm"), (2, "llm")]
    assert report(h, ref).ocr_pages == [1, 2]
    assert h.audit() == ["MASTER_DOCUMENT_PARSED"]
    # one page per call, for this document, charged to its tenant and project
    assert reader.pages == [1, 2]
    call = reader.calls[0]
    assert call["subject"] == {"master_document_id": str(ref.ref_id)}
    assert (call["scope"].tenant_id, call["scope"].project_id) == (ref.tenant_id, PROJECT)
    assert row.derived_json_key != text_pass  # the text pass's file is replaced...
    with pytest.raises(FileNotFoundError):
        h.storage.get(text_pass or "")  # ...and deleted (no other record uses it)


def test_mdocr_t01_an_image_and_a_tenant_wide_document_are_read(h: Harness) -> None:
    ref = waiting(h, "board.png", docs("scan.png"), project=None)
    reader = FakeReader()
    assert run_ocr(h, ref, reader).ids == [ref.ref_id]
    assert reader.calls[0]["scope"].project_id == ZERO  # the tenant's master documents' scope


def test_mdocr_t01_in_a_mixed_pdf_only_the_scanned_page_is_sent(h: Harness) -> None:
    ref = waiting(h, "costing.pdf", make_pdf([LONG, ""]))
    reader = FakeReader()
    assert run_ocr(h, ref, reader).ids == [ref.ref_id]
    assert reader.pages == [2]
    _, doc = h.derived(ref)
    assert [(b.page, b.text) for b in doc.blocks] == [(1, LONG), (2, "Text of page 2.")]


def test_mdocr_t02_text_pdf_makes_no_ocr_call(h: Harness) -> None:
    ref = h.add("costing.pdf", make_pdf([LONG, LONG + " two"]))
    assert parse_master_document_for(h.deps, ref).ids == [ref.ref_id]
    reader = FakeReader()
    assert run_ocr(h, ref, reader).ids == [ref.ref_id]  # already PARSED: its answer, no call
    assert reader.calls == [] and h.audit() == ["MASTER_DOCUMENT_PARSED"]


@pytest.mark.parametrize(
    "answer",
    [
        OcrPage(page=1, markdown="", unreadable=True),
        OcrPage(page=1, markdown="   "),
        LlmRequestRejected("the model refused the page"),
    ],
    ids=["unreadable", "no-text", "refused"],
)
def test_mdocr_t03_ocr_unavailable_is_empty(h: Harness, answer: object) -> None:
    ref = waiting(h, "costing.pdf", make_pdf([""]))
    assert run_ocr(h, ref, FakeReader({1: answer})).ids == []
    row = h.row(ref)
    assert (row.parse_status, row.parse_code) == ("FAILED", ErrorCode.EMPTY.value)
    assert report(h, ref).unreadable_pages == [1] and report(h, ref).warnings
    assert h.audit() == ["MASTER_DOCUMENT_PARSE_FAILED"]


def test_mdocr_too_many_pages_is_parse_error_without_a_call(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(master_ocr, "MAX_OCR_PAGES", 1)
    ref = waiting(h, "costing.pdf", make_pdf(["", ""]))
    reader = FakeReader()
    assert run_ocr(h, ref, reader).ids == []
    assert h.row(ref).parse_code == ErrorCode.PARSE_ERROR.value and reader.calls == []


def test_mdocr_a_second_run_returns_the_first_answer(h: Harness) -> None:
    ref = waiting(h, "costing.pdf", make_pdf([""]))
    assert run_ocr(h, ref, FakeReader()).ids == [ref.ref_id]
    again = FakeReader()
    assert run_ocr(h, ref, again).ids == [ref.ref_id] and again.calls == []
    assert h.audit() == ["MASTER_DOCUMENT_PARSED"]


def test_mdocr_a_document_with_no_pages_waiting_is_not_this_steps(h: Harness) -> None:
    ref = h.add("rules.md", docs("sample.md"))  # PENDING: never parsed
    with pytest.raises(ApplicationError) as caught:
        run_ocr(h, ref, FakeReader())
    assert caught.value.type == master_ocr.NOTHING_TO_READ and caught.value.non_retryable
