"""Masters engine API (E3.2): entries, versions and snapshots under `/admin/masters`, and the
master documents of E3.8 under `/admin/master-documents`.

Snapshots are made by the modules that use the masters (SOW generation, knowledge builds) through
`service.create_snapshot`; the API only reads them.
"""

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, Form, Header, Query, Request, Response, UploadFile
from sbam_contracts.api import Page
from sbam_contracts.documents import MAX_FILE_BYTES
from sbam_contracts.masters import MasterStatus, MasterType, SourceKind
from sbam_contracts.masters_api import (
    ImportMode,
    MasterDocumentList,
    MasterDocumentOut,
    MasterDocumentPatch,
    MasterEntry,
    MasterEntryCreate,
    MastersSnapshot,
    MasterTypes,
    MasterVersionCreate,
    RoutedMasterType,
)
from sbam_contracts.masters_parse import MAX_PREVIEW_ROWS, MasterFileParseResult
from sbam_contracts.masters_scan import (
    MastersImportAccepted,
    MastersScanKind,
    MastersScanStatus,
)
from sbam_contracts.masters_v03 import (
    MAX_BULK_ROWS,
    MasterBulkReport,
    MasterBulkRequest,
    MasterList,
    MasterSamplesReport,
)
from sbam_contracts.masters_workbook import MAX_WORKBOOK_BYTES
from sbam_contracts.rules_workspace import (
    DuplicateDismissRequest,
    RuleCounts,
    RuleHistory,
    RuleHygiene,
    RuleMergeRequest,
    RuleRejectRequest,
    RuleReview,
    RuleSettingDoc,
    RuleSummary,
)
from sqlalchemy.orm import Session

from sbam_api.core.auth import CurrentUser, admin
from sbam_api.core.conventions import (
    content_disposition,
    etag,
    validate_idempotency_key,
)
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.request_session import request_scoped
from sbam_api.db.session import app_sessions
from sbam_api.identity.assurance import require_assurance
from sbam_api.masters import (
    bulk,
    documents,
    exporter,
    lists,
    models,
    parse,
    rule_settings,
    rules_hygiene,
    rules_service,
    samples,
    scans,
    service,
)
from sbam_api.storage.router import backend
from sbam_api.temporal.deps import temporal_client

router = APIRouter(tags=["masters"])
ASSURANCE_MAX_AGE = 300  # privileged tenant-data changes need a fresh acr-2 authentication

Admin = Annotated[CurrentUser, Depends(admin)]


def db(request: Request) -> Iterator[Session]:
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]
Prefer = Annotated[str | None, Header()]
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]
PREFERENCE_APPLIED = {"Preference-Applied": "respond-async"}


def _out(
    entry: models.MasterEntry,
    version: models.MasterEntryVersion,
    response: Response | None = None,
) -> MasterEntry:
    if response is not None:
        response.headers["ETag"] = etag(entry.row_version)
    return MasterEntry(
        id=entry.id,
        tenant_id=entry.tenant_id,
        project_id=entry.project_id,
        master_type=MasterType(entry.master_type),
        stable_id=entry.stable_id,
        row_label=entry.row_label,
        status=MasterStatus(entry.status),
        source_kind=SourceKind(entry.source_kind),
        version=version.version,
        payload=version.payload,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
    )


def _snapshot(row: models.MasterSnapshot) -> MastersSnapshot:
    return MastersSnapshot.model_validate(
        {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "project_id": row.project_id,
            "entries": row.entries,
            "documents": row.documents or [],
            "sha256": row.sha256,
            "created_at": row.created_at,
        }
    )


# Declared before `/{master_type}/…` so "snapshots", "import", "export" and "template" are never
# read as a master type.
@router.get("/admin/masters/snapshots/{snapshot_id}")
def get_snapshot(snapshot_id: uuid.UUID, user: Admin, session: Db) -> MastersSnapshot:
    return _snapshot(service.get_snapshot(session, user, snapshot_id))


@router.get("/admin/masters/scans/{scan_id}")
def get_scan(scan_id: uuid.UUID, request: Request, user: Admin, session: Db) -> MastersScanStatus:
    """The state of a scan started with `Prefer: respond-async` and, once DONE or FAILED, its
    result (#609); 404 for another tenant's scan."""
    return scans.status(session, user, backend(request), scan_id)


@router.post(
    "/admin/masters/import",
    status_code=202,
    response_model=MastersImportAccepted,
    responses={202: {"description": "Scan and import run started"}},
)
async def import_workbook(
    request: Request,
    file: UploadFile,
    user: Admin,
    response: Response,
    prefer: Prefer = None,
    idempotency_key: IdempotencyKey = None,
    mode: Annotated[ImportMode, Form()] = ImportMode.VALIDATE_ONLY,
    project_id: Annotated[uuid.UUID | None, Form()] = None,
) -> MastersImportAccepted:
    """Validate or upsert the BAM 0.2 masters workbook (E3.3); see `importer`.

    The answer is always 202 `MastersImportAccepted` (#609, ADR 0042): the scan and the import run
    in Temporal, read the result at `GET /admin/masters/scans/{scan_id}`. An `Idempotency-Key` is
    required (400 without); `Prefer: respond-async` is answered with `Preference-Applied`.
    """
    runtime = runtime_for(request.app.state)
    if runtime is not None:  # the joined admin command needs acr 2 whatever the mode
        require_assurance(user, minimum=2, max_age=ASSURANCE_MAX_AGE)  # before the body is read
    data = await file.read(MAX_WORKBOOK_BYTES + 1)  # one byte over is enough to answer 413
    key = validate_idempotency_key(idempotency_key)
    upload = scans.Upload(MastersScanKind.IMPORT, file.filename or "", data, project_id, mode=mode)
    accepted = await scans.accept(
        app_sessions(request.app.state),
        lambda: temporal_client(request),
        user,
        backend(request),
        upload,
        key,
        runtime,
    )
    response.status_code = 202
    if scans.wants_async(prefer):
        response.headers.update(PREFERENCE_APPLIED)
    return accepted


@router.post("/admin/masters/parse")
async def parse_file(
    request: Request,
    file: UploadFile,
    user: Admin,
    session: Db,
    rows: Literal["preview", "all"] = "preview",
) -> MasterFileParseResult:
    """Headers, rows and the row count of each sheet of an .xlsx, .csv or .json file, for Add
    files / Import agents (#784); see `parse`. Read-only. `preview` (the mapping step) carries up
    to 50 rows, `all` (the import) up to the 5,000-row bulk limit; `truncated` marks a sheet with
    more."""
    data = await file.read(MAX_WORKBOOK_BYTES + 1)  # one byte over is enough to answer 413
    return await asyncio.to_thread(
        parse.parse_file,
        session,
        user,
        request.app.state.settings,
        backend(request),
        file.filename or "",
        data,
        MAX_BULK_ROWS if rows == "all" else MAX_PREVIEW_ROWS,
    )


@router.get("/admin/master-types")
def master_types(user: Admin) -> MasterTypes:
    """The frozen BAM 0.2 layout: columns with row-3 descriptions, schemas and the README."""
    return exporter.master_types()


@router.get(
    "/admin/masters/export",
    response_class=Response,
    responses={200: {"content": {exporter.XLSX: {}}, "description": "The masters workbook"}},
)
def export_workbook(
    request: Request, user: Admin, session: Db, project_id: uuid.UUID | None = None
) -> Response:
    """The caller's masters in the BAM 0.2 layout (E3.4); see `exporter`."""
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.masters import joined  # lazy: import cycle

        name, data = joined.export_via_runtime(runtime, user, project_id, None)
        return _xlsx(name, data)
    name, data = exporter.export(session, user, project_id)
    return _xlsx(name, data)


@router.get(
    "/admin/masters/template",
    response_class=Response,
    responses={200: {"content": {exporter.XLSX: {}}, "description": "The empty template"}},
)
def workbook_template(user: Admin) -> Response:
    """The empty BAM 0.2 workbook: README, header rows and the frozen Filetype rows (E3.4)."""
    return _xlsx("BAM_masters_template.xlsx", exporter.template())


def _xlsx(name: str, data: bytes) -> Response:
    headers = {
        "Content-Disposition": content_disposition(name),
        "Cache-Control": "no-store",
    }
    return Response(content=data, media_type=exporter.XLSX, headers=headers)


@router.post("/admin/masters/samples")
def load_samples(
    user: Admin, session: Db, request: Request, idempotency_key: IdempotencyKey = None
) -> MasterSamplesReport:
    """Load BuLLM samples (#1355): the reference workbook rows for this tenant; existing ids are
    skipped, never overwritten, so a second load writes nothing. Rules arrive as drafts."""
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        return samples.load_samples(session, user)
    from sbam_api.masters import joined  # lazy: import cycle

    return joined.load_samples_via_runtime(runtime, user, idempotency_key)  # type: ignore[no-any-return]


@router.post("/admin/masters/{master_type}", status_code=201)
def create_entry(
    master_type: MasterType,
    body: MasterEntryCreate,
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    idempotency_key: IdempotencyKey = None,
) -> MasterEntry:
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        return _out(*service.create_entry(session, user, master_type, body), response)
    from sbam_api.masters import joined  # lazy: import cycle

    done = joined.create_entry_via_runtime(runtime, user, master_type, body, idempotency_key)
    return _out(*service.get_entry(session, user, master_type, done), response)


@router.get("/admin/masters/{master_type}")
def list_entries(
    master_type: MasterType,
    user: Admin,
    session: Db,
    project_id: uuid.UUID | None = None,
    include_retired: bool = False,
) -> Page[MasterEntry]:
    """Retired entries are hidden unless `include_retired=true` (#782)."""
    rows = service.list_entries(session, user, master_type, project_id, include_retired)
    return Page[MasterEntry](items=[_out(e, v) for e, v in rows])


@router.post("/admin/masters/{master_type}/bulk")
def bulk_rows(
    master_type: MasterType,
    body: MasterBulkRequest,
    user: Admin,
    session: Db,
    request: Request,
    project_id: uuid.UUID | None = None,
    idempotency_key: IdempotencyKey = None,
) -> MasterBulkReport:
    """Validate or add many rows of one master at once (#782); see `bulk`."""
    runtime = runtime_for(request.app.state)
    if runtime is None or body.mode == "validate-only":  # a dry run writes nothing: no command
        return bulk.bulk_rows(session, user, master_type, body, project_id)
    from sbam_api.masters import joined  # lazy: import cycle

    return joined.bulk_rows_via_runtime(  # type: ignore[no-any-return]
        runtime, user, master_type, body, project_id, idempotency_key
    )


@router.get("/admin/masters/{master_type}/{entry_id}")
def get_entry(
    master_type: MasterType, entry_id: uuid.UUID, user: Admin, session: Db, response: Response
) -> MasterEntry:
    return _out(*service.get_entry(session, user, master_type, entry_id), response)


@router.post("/admin/masters/{master_type}/{entry_id}/versions", status_code=201)
def create_version(
    master_type: MasterType,
    entry_id: uuid.UUID,
    body: MasterVersionCreate,
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: IdempotencyKey = None,
) -> MasterEntry:
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        entry, version = service.new_version(session, user, master_type, entry_id, body, if_match)
        return _out(entry, version, response)
    from sbam_api.masters import joined  # lazy: import cycle

    done = joined.new_version_via_runtime(
        runtime, user, master_type, entry_id, body, if_match, idempotency_key
    )
    return _out(*service.get_entry(session, user, master_type, done), response)


@router.post("/admin/masters/{master_type}/{entry_id}/retire")
def retire_entry(
    master_type: MasterType,
    entry_id: uuid.UUID,
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: IdempotencyKey = None,
) -> MasterEntry:
    """Retire is the only delete: status RETIRED, every version kept (#782)."""
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        entry, version = service.retire_entry(session, user, master_type, entry_id, if_match)
        return _out(entry, version, response)
    from sbam_api.masters import joined  # lazy: import cycle

    done = joined.retire_via_runtime(
        runtime, user, master_type, entry_id, if_match, idempotency_key
    )
    return _out(*service.get_entry(session, user, master_type, done), response)


# --- Rules workspace lifecycle (#1351) ------------------------------------------------------


@router.get("/admin/rules")
def list_rules(
    user: Admin,
    session: Db,
    project_id: uuid.UUID | None = None,
    status: Literal["draft", "active", "retired", "all"] = "all",
) -> Page[RuleSummary]:
    """The Rules workspace rows of a scope, with family, category, used-by and review state."""
    today = datetime.now(UTC).date()
    return Page[RuleSummary](
        items=rules_service.list_rules(session, user, project_id, status, today)
    )


@router.post("/admin/rules/{entry_id}/approve")
def approve_rule(
    entry_id: uuid.UUID,
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: IdempotencyKey = None,
) -> MasterEntry:
    """Draft -> Active: a new version, audited (409 INVALID_TRANSITION otherwise)."""
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        entry, version = rules_service.approve(session, user, entry_id, if_match)
        return _out(entry, version, response)
    from sbam_api.masters import joined  # lazy: import cycle

    done = joined.approve_via_runtime(runtime, user, entry_id, if_match, idempotency_key)
    return _out(*service.get_entry(session, user, MasterType.RULES, done), response)


@router.post("/admin/rules/{entry_id}/reject")
def reject_rule(
    entry_id: uuid.UUID,
    body: RuleRejectRequest,
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: IdempotencyKey = None,
) -> MasterEntry:
    """Draft or Active -> Retired with the reason kept on the rule: a new version, audited."""
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        entry, version = rules_service.reject(session, user, entry_id, body.reason, if_match)
        return _out(entry, version, response)
    from sbam_api.masters import joined  # lazy: import cycle

    done = joined.reject_via_runtime(
        runtime, user, entry_id, body.reason, if_match, idempotency_key
    )
    return _out(*service.get_entry(session, user, MasterType.RULES, done), response)


@router.get("/admin/rules/review")
def rules_review(user: Admin, session: Db, project_id: uuid.UUID | None = None) -> RuleReview:
    """The drafts waiting for a decision, oldest first, with near-duplicates and checks (#1352)."""
    return rules_hygiene.review(session, user, project_id, datetime.now(UTC).date())


@router.get("/admin/rules/hygiene")
def rules_hygiene_report(
    user: Admin, session: Db, project_id: uuid.UUID | None = None
) -> RuleHygiene:
    """Due for review, duplicates, never used, no source or owner, dangling references (#1352)."""
    return rules_hygiene.hygiene(session, user, project_id, datetime.now(UTC).date())


@router.get("/admin/rules/counts")
def rules_counts(user: Admin, session: Db, project_id: uuid.UUID | None = None) -> RuleCounts:
    """The status chips and the nav badge (#1352)."""
    return rules_hygiene.counts(session, user, project_id, datetime.now(UTC).date())


@router.post("/admin/rules/duplicates/dismiss", status_code=204)
def dismiss_duplicate(
    body: DuplicateDismissRequest,
    user: Admin,
    session: Db,
    request: Request,
    idempotency_key: IdempotencyKey = None,
) -> Response:
    """Keep both rules of a near-duplicate pair (#1352)."""
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        rules_hygiene.dismiss(session, user, body.a, body.b)
    else:
        from sbam_api.masters import joined  # lazy: import cycle

        joined.dismiss_via_runtime(runtime, user, body.a, body.b, idempotency_key)
    return Response(status_code=204)


@router.post("/admin/rules/{entry_id}/merge")
def merge_rule(
    entry_id: uuid.UUID,
    body: RuleMergeRequest,
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: IdempotencyKey = None,
) -> MasterEntry:
    """Retire a draft as merged into another live rule: a new version, audited (#1352)."""
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        entry, version = rules_hygiene.merge(session, user, entry_id, body.into, if_match)
        return _out(entry, version, response)
    from sbam_api.masters import joined  # lazy: import cycle

    done = joined.merge_via_runtime(runtime, user, entry_id, body.into, if_match, idempotency_key)
    return _out(*service.get_entry(session, user, MasterType.RULES, done), response)


@router.get("/admin/rules/{entry_id}/history")
def rule_history(entry_id: uuid.UUID, user: Admin, session: Db) -> RuleHistory:
    """Every version of a rule, newest first."""
    return rules_service.history(session, user, entry_id)


# --- template lists (#782) ------------------------------------------------------------------


@router.get(
    "/admin/master-lists/{key}",
    response_model=MasterList,
    responses={200: {"content": {"text/csv": {}}, "description": "The list, or its CSV"}},
)
def get_master_list(
    key: str,
    user: Admin,
    session: Db,
    response: Response,
    as_format: Annotated[Literal["json", "csv"], Query(alias="format")] = "json",
) -> MasterList | Response:
    body, row_version = lists.get_list(session, user, key)
    if as_format == "csv":
        headers = {
            "Content-Disposition": content_disposition(f"{key}.csv"),
            "Cache-Control": "no-store",
            "ETag": etag(row_version),
        }
        return Response(lists.to_csv(body), media_type="text/csv; charset=utf-8", headers=headers)
    response.headers["ETag"] = etag(row_version)
    return body


@router.put("/admin/master-lists/{key}")
def put_master_list(
    key: str,
    body: MasterList,
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: IdempotencyKey = None,
) -> MasterList:
    """Replace the whole list; `If-Match: "0"` for its first save."""
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        saved, row_version = lists.put_list(session, user, key, body, if_match)
    else:
        from sbam_api.masters import joined  # lazy: import cycle

        saved, row_version = joined.put_list_via_runtime(
            runtime, user, key, body, if_match, idempotency_key
        )
    response.headers["ETag"] = etag(row_version)
    return saved


# --- Rules workspace settings (#1353) ---------------------------------------------------------


@router.get("/admin/rule-settings/{key}", response_model=RuleSettingDoc)
def get_rule_setting(key: str, user: Admin, session: Db, response: Response) -> RuleSettingDoc:
    """RBAC matrix, guardrails, guardrail lists or costing tables; the defaults, ETag "0", until
    the first save."""
    doc, row_version = rule_settings.get_setting(session, user, key)
    response.headers["ETag"] = etag(row_version)
    return doc


@router.put("/admin/rule-settings/{key}", response_model=RuleSettingDoc)
def put_rule_setting(
    key: str,
    body: Annotated[dict[str, Any], Body()],
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: IdempotencyKey = None,
) -> RuleSettingDoc:
    """Replace the whole document; `If-Match: "0"` for its first save."""
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        saved, row_version = rule_settings.put_setting(session, user, key, body, if_match)
    else:
        from sbam_api.masters import joined  # lazy: import cycle

        saved, row_version = joined.put_setting_via_runtime(
            runtime, user, key, body, if_match, idempotency_key
        )
    response.headers["ETag"] = etag(row_version)
    return saved


# --- master documents (E3.8) ----------------------------------------------------------------


def _document(row: models.MasterDocument, response: Response | None = None) -> MasterDocumentOut:
    if response is not None:
        response.headers["ETag"] = etag(row.row_version)
    return documents.to_out(row)


@router.post(
    "/admin/master-documents",
    status_code=202,
    response_model=MastersImportAccepted,
    responses={202: {"description": "Scan run started"}},
)
async def attach_document(
    request: Request,
    file: UploadFile,
    user: Admin,
    response: Response,
    prefer: Prefer = None,
    idempotency_key: IdempotencyKey = None,
    project_id: Annotated[uuid.UUID | None, Form()] = None,
    master_type: Annotated[RoutedMasterType | None, Form()] = None,
) -> MastersImportAccepted:
    """Attach a context file: scan, route by its Filetype (E3.8).

    The answer is always 202 `MastersImportAccepted` (#609, ADR 0042): the scan runs in Temporal and
    the document is in the result of `GET /admin/masters/scans/{scan_id}`. An `Idempotency-Key` is
    required (400 without); `Prefer: respond-async` is answered with `Preference-Applied`.
    """
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        require_assurance(user, minimum=2, max_age=ASSURANCE_MAX_AGE)  # before the body is read
    data = await file.read(MAX_FILE_BYTES + 1)  # one byte over is enough to answer 413
    chosen = MasterType(master_type) if master_type else None
    key = validate_idempotency_key(idempotency_key)
    upload = scans.Upload(
        MastersScanKind.DOCUMENT, file.filename or "", data, project_id, master_type=chosen
    )
    accepted = await scans.accept(
        app_sessions(request.app.state),
        lambda: temporal_client(request),
        user,
        backend(request),
        upload,
        key,
        runtime,
    )
    response.status_code = 202
    if scans.wants_async(prefer):
        response.headers.update(PREFERENCE_APPLIED)
    return accepted


@router.get("/admin/master-documents")
def list_documents(
    user: Admin,
    session: Db,
    master_type: MasterType | None = None,
    project_id: uuid.UUID | None = None,
) -> MasterDocumentList:
    rows = documents.listing(session, user, master_type, project_id)
    return MasterDocumentList(items=[documents.to_out(r) for r in rows])


@router.get("/admin/master-documents/{document_id}")
def get_document(
    document_id: uuid.UUID, user: Admin, session: Db, response: Response
) -> MasterDocumentOut:
    return _document(documents.get(session, user, document_id), response)


@router.patch("/admin/master-documents/{document_id}")
def route_document(
    document_id: uuid.UUID,
    body: MasterDocumentPatch,
    user: Admin,
    session: Db,
    response: Response,
    request: Request,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: IdempotencyKey = None,
) -> MasterDocumentOut:
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        row = documents.reroute(
            session, user, document_id, MasterType(body.master_type), body.master_entry_id, if_match
        )
    else:
        from sbam_api.masters import joined  # lazy: import cycle

        row = joined.reroute_document_via_runtime(
            runtime,
            user,
            document_id,
            MasterType(body.master_type),
            body.master_entry_id,
            if_match,
            idempotency_key,
        )
    return _document(row, response)
