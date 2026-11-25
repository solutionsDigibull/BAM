"""The `ocr_master_document` activity (#1101): the vision model reads a master document's scanned
pages, the same way `ocr_document` reads an upload's (E4.8).

Runs after `parse_master_document` left a master document PARSING with pages in
`parse_report.ocr_needed_pages` (a scanned PDF page, or every frame of an image). Everything per
page is `ocr.py`'s: `read_page` renders one page and sends it alone to `sbam-ocr`, with the master
document's id as the subject and its tenant and project as the LLM scope (so the budgets apply);
`ocr_parsed` merges the answers with the text pass. The document is PARSED when at least one page
has text, otherwise FAILED `EMPTY` with the per-page warnings. More than `MAX_OCR_PAGES` pages is
FAILED `PARSE_ERROR`, like an upload.

A master document has no column for its detected type: the type is detected again from the stored
file (`detect` is pure and the file is read anyway). A document that already ended PARSED or FAILED
returns its answer, so a retry or a workflow that asks twice changes nothing. A transport error is
raised for Temporal to retry; after the last attempt the workflow calls
`mark_master_document_failed`. Page images are never stored or logged; nothing here logs text or
file names.
"""

import asyncio
from dataclasses import dataclass

from sbam_api.db.repository import TenantContext
from sbam_contracts.api import ErrorCode
from sbam_contracts.documents import MAX_OCR_PAGES, ParseReport
from sbam_contracts.masters_api import ParseStatus
from sbam_contracts.pipeline import IdsResult, StageRef
from sbam_contracts.runs import TaskQueue
from temporalio import activity
from temporalio.exceptions import ApplicationError

from sbam_workers.ingest import ocr
from sbam_workers.ingest.detect import HEAD_BYTES, Detected, detect
from sbam_workers.ingest.loaders import Heartbeat, ParseError, no_heartbeat
from sbam_workers.ingest.master_documents import (
    _DONE,
    MasterDeps,
    _fail,
    _gone,
    _load,
    _outcome,
    require_clean,
    store_and_finish,
)
from sbam_workers.ingest.ocr import OcrDeps, OcrRun, Page, ocr_parsed, read_page
from sbam_workers.registry import activity_for

NOTHING_TO_READ = "NothingToRead"  # PENDING, or PARSING with no pages listed: not this step's


@dataclass(frozen=True)
class _Waiting:
    key: str  # the stored file
    name: str  # its title, for type detection only
    json_key: str | None  # the text pass's doc.json
    report: ParseReport


async def ocr_master_document_for(
    deps: OcrDeps, inp: StageRef, run: OcrRun, beat: Heartbeat = no_heartbeat
) -> IdsResult:
    """The id of the document when it ends PARSED, nothing when it ends FAILED."""
    ctx = TenantContext(inp.tenant_id)
    master = MasterDeps(deps.sessions, deps.storage)
    waiting = await asyncio.to_thread(_pending, master, ctx, inp)
    if isinstance(waiting, IdsResult):  # an earlier attempt finished it
        return waiting
    pages_needed = waiting.report.ocr_needed_pages

    if len(pages_needed) > MAX_OCR_PAGES:
        failed = ParseReport(warnings=[f"more than {MAX_OCR_PAGES} pages need OCR"])
        return await asyncio.to_thread(_fail, master, ctx, inp, ErrorCode.PARSE_ERROR, failed)
    try:
        data = await asyncio.to_thread(deps.storage.get, waiting.key)
    except FileNotFoundError:
        raise _gone("stored file") from None
    found = detect(waiting.name, data[:HEAD_BYTES])  # a PDF or an image: never a ZIP container
    if not isinstance(found, Detected):  # the parse step detected it: only a changed file gets here
        failed = ParseReport(warnings=[found.code.value])
        return await asyncio.to_thread(_fail, master, ctx, inp, found.code, failed)
    try:
        source = await asyncio.to_thread(deps.open_source, data, found.detected_type)
    except ParseError as exc:
        failed = ParseReport(warnings=[str(exc)[:200]])
        return await asyncio.to_thread(_fail, master, ctx, inp, exc.code, failed)

    pages: list[Page] = []
    try:
        for n in pages_needed:
            beat()
            pages.append(
                await read_page(deps, inp, run, source, n, subject_key="master_document_id")
            )
    finally:
        source.close()
    return await asyncio.to_thread(_finish, deps, master, ctx, inp, waiting, found.row_label, pages)


def _pending(deps: MasterDeps, ctx: TenantContext, inp: StageRef) -> IdsResult | _Waiting:
    with deps.sessions() as session:
        row = _load(session, ctx, inp.ref_id)
        require_clean(row)
        if row.parse_status in _DONE:
            return _outcome(row)
        report = ParseReport.model_validate(row.parse_report) if row.parse_report else None
        if (
            row.parse_status != ParseStatus.PARSING.value
            or not report
            or not report.ocr_needed_pages
        ):
            raise ApplicationError(
                "nothing to read by OCR for this master document",
                type=NOTHING_TO_READ,
                non_retryable=True,
            )
        return _Waiting(row.storage_key, row.title, row.derived_json_key, report)


def _finish(
    deps: OcrDeps,
    master: MasterDeps,
    ctx: TenantContext,
    inp: StageRef,
    waiting: _Waiting,
    row_label: str,
    pages: list[Page],
) -> IdsResult:
    parsed, has_text = ocr_parsed(deps, waiting.json_key, waiting.report, pages)
    if not has_text:  # no page has any text: nothing was read
        return _fail(master, ctx, inp, ErrorCode.EMPTY, parsed.report)
    return store_and_finish(master, ctx, inp, row_label, parsed)


@activity_for(TaskQueue.INGEST)
@activity.defn(name="ocr_master_document")
async def ocr_master_document(inp: StageRef) -> IdsResult:
    info = activity.info()
    run = OcrRun(info.workflow_id or "", info.activity_id, info.attempt, info.workflow_run_id or "")
    return await ocr_master_document_for(ocr._deps(), inp, run, activity.heartbeat)
