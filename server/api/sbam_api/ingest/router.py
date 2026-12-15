"""Upload endpoints (TD §8.5): `POST /projects/{id}/uploads` and the tusd hook (E4.2).

The hook is called by tusd, not by a user: it authenticates with `X-Tusd-Hook-Secret` (compared in
constant time; 401 otherwise and nothing is read or written). It answers 200 with tusd's hook
response, where a refused upload is `RejectUpload` with the problem+json body.

Documents (E4.9): `GET /projects/{id}/documents` lists them (`?include_deleted=true` adds the ones
in the 90-day bin), `DELETE .../documents/{id}` soft-deletes one and `POST .../restore` brings it
back. The rules live in `sbam_api.ingest.retention`.

Relevance (#802): `POST .../documents/relevance/rescore` scores every parsed document against the
project's current goal in the background (`RelevanceRescore`): 202 `{"run": Run}`, 409 without a
goal, 503 when Temporal is down. A newer call replaces a running re-score.

Access (#895): `GET .../documents/{id}/access` answers a 5-minute signed link to the stored
original of a released document (409 `DOCUMENT_NOT_RELEASED` while scanning, rejected, scan-failed
or deleted, 410 purged, 404 unassigned / other tenant). `GET /document-access/{id}?t&p&exp&sig`
serves it as an attachment; the signature binds tenant, project, document and expiry, and the
document is re-checked on every download.

Retry (E4.13): `POST .../documents/{id}/retry` puts a document whose scan or parse failed back to
SCANNING and starts `DocumentIngestion` for it again: 202 `{"run": Run}`. 409 when it has not failed
(an infected file included), 404 unassigned / other tenant / deleted, 423 when a frozen version uses
it, 503 when Temporal is down (the document stays failed). A repeated `Idempotency-Key` answers the
same run and starts nothing.
"""

import asyncio
import hmac
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from sbam_contracts.api import ErrorCode, Page
from sbam_contracts.documents import DocumentAccess, DocumentOut, UploadRequest, UploadToken
from sbam_contracts.runs import Run, RunAccepted, SubjectType
from sqlalchemy.orm import Session, sessionmaker

from sbam_api.audit.repository import record
from sbam_api.core.auth import CurrentUser, authenticated, fde, internal
from sbam_api.core.conventions import ApiError, content_disposition, not_found
from sbam_api.core.ids import uuid7
from sbam_api.core.joined_mode import runtime_for
from sbam_api.core.logging import correlation_id_var
from sbam_api.core.request_session import request_scoped
from sbam_api.core.settings import Settings
from sbam_api.db.repository import TenantContext
from sbam_api.db.routing import RoutedSessions, worker_tenant_scope
from sbam_api.db.session import app_sessions
from sbam_api.identity.session_policy import SessionRole
from sbam_api.ingest import access, relevance, retention, service, tusd
from sbam_api.ingest.ingestion import start_ingestion_run, start_waiting
from sbam_api.ingest.public_url import tus_endpoint_for
from sbam_api.ingest.rules import STAGING
from sbam_api.projects.guard import active_project
from sbam_api.storage.base import CHUNK
from sbam_api.storage.router import backend
from sbam_api.storage.signing import link_holder
from sbam_api.temporal.client import OrchestratorUnavailable
from sbam_api.temporal.deps import temporal_client
from sbam_api.temporal.repository import TemporalRunRepository, to_run
from sbam_api.tenancy.principal_sessions import PrincipalPurpose, PrincipalUnavailableError

router = APIRouter(tags=["ingest"])

Project = Annotated[UUID, Depends(active_project)]  # assigned FDE; archived: writes 409
User = Annotated[CurrentUser, Depends(fde)]


def db(request: Request) -> Iterator[Session]:
    """The request's one session (#670): shared with the auth path, closed when the request ends."""
    with request_scoped(app_sessions(request.app.state), settle=False) as session:
        yield session


Db = Annotated[Session, Depends(db)]


def _unavailable() -> ApiError:
    return ApiError(
        503, ErrorCode.SERVICE_UNAVAILABLE, "Uploads unavailable", "Uploads are not configured."
    )


def _secret(settings: Settings) -> str:
    """The hook secret: what tusd's hooks prove they know. Fail closed: none, no uploads."""
    if settings.tusd_hook_secret is None:
        raise _unavailable()
    return settings.tusd_hook_secret.get_secret_value()


def _token_key(settings: Settings) -> str:
    """The key upload tokens are signed with (A-14: not the hook secret)."""
    key = settings.upload_token_secret()
    if key is None:
        raise _unavailable()
    return key


@router.post("/projects/{project_id}/uploads", status_code=201, response_model=UploadToken)
def create_upload_token(
    project_id: Project,
    body: UploadRequest,
    request: Request,
    user: User,
    session: Db,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> UploadToken:
    settings: Settings = request.app.state.settings
    key = _token_key(settings)
    # DIG-5: never hand a hosted site's browser a localhost endpoint (see ingest/public_url.py)
    endpoint = tus_endpoint_for(
        settings.tusd_public_url,
        request.headers.get("x-forwarded-host"),
        request.headers.get("x-forwarded-proto"),
    )
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        return service.request_upload(session, user, project_id, body, key, endpoint)
    from sbam_api.ingest import joined  # lazy: import cycle

    return joined.request_upload_via_runtime(
        runtime, user, project_id, body, key, endpoint, idempotency_key
    )


def _usage(request: Request) -> retention.DocumentUsage:
    """What knows which documents a frozen workflow version uses: the frozen `workflow_versions`
    (DF-18). `app.state.document_usage` replaces it, e.g. in tests."""
    # Imported here: the versioning package loads its router, which reaches back into ingest.
    from sbam_api.versioning.usage import FrozenDocumentUsage

    usage: retention.DocumentUsage = getattr(request.app.state, "document_usage", None) or (
        FrozenDocumentUsage()
    )
    return usage


@router.get("/projects/{project_id}/documents", response_model=Page[DocumentOut])
def list_documents(
    project_id: Project,
    user: User,
    session: Db,
    include_deleted: bool = False,
) -> Page[DocumentOut]:
    return Page[DocumentOut](
        items=retention.list_documents(session, user, project_id, include_deleted=include_deleted)
    )


@router.get("/projects/{project_id}/documents/{document_id}/access", response_model=DocumentAccess)
def document_access(
    project_id: Project,
    document_id: UUID,
    request: Request,
    user: User,
    session: Db,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> DocumentAccess:
    """A short-lived signed link to the stored original of one released document (#895)."""
    signing = request.app.state.settings.storage_signing_key
    secret = signing.get_secret_value() if signing else None
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        return access.issue_access(session, user, project_id, document_id, secret)
    from sbam_api.ingest import joined  # lazy: import cycle

    return joined.issue_access_via_runtime(
        runtime, user, project_id, document_id, secret, idempotency_key
    )


@router.get(
    "/document-access/{document_id}",
    response_class=StreamingResponse,
)
def document_content(
    document_id: UUID,
    t: str,
    p: str,
    exp: int,
    sig: str,
    request: Request,
    session: Db,
    user: Annotated[CurrentUser, Depends(authenticated)],
) -> StreamingResponse:
    """The original, only for the account and session the link was issued to, while that session is
    live, and only while the document is still released (A-04). A copied URL is not a credential.
    Always an attachment: the browser never renders it in the app's origin."""
    settings: Settings = request.app.state.settings
    secret = settings.storage_signing_key
    try:
        tenant_id, project_id = UUID(t), UUID(p)
    except ValueError:
        raise ApiError(
            403, ErrorCode.FORBIDDEN, "Download link is invalid or has expired"
        ) from None
    if user.tenant_id != tenant_id:  # a link never crosses tenants, whatever its signature says
        raise ApiError(403, ErrorCode.FORBIDDEN, "Download link is invalid or has expired")
    # The link authorizes nothing by itself: the holder must STILL hold the project grant now (an
    # FDE removed from the project loses every previously issued link at once).
    via_assignment = project_id in user.assigned_project_ids
    if not via_assignment and not user.roles & {"sbam-admin", "super-admin"}:
        raise ApiError(403, ErrorCode.FORBIDDEN, "Download link is invalid or has expired")
    access.verify(
        secret.get_secret_value() if secret else None,
        tenant_id,
        project_id,
        document_id,
        exp,
        sig,
        link_holder(user.user_id, user.session_id),
    )
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.ingest import joined  # lazy: import cycle

        document, version = joined.document_downloaded_via_runtime(
            runtime,
            user,
            tenant_id,
            project_id,
            document_id,
            SessionRole.FDE if via_assignment else SessionRole.ADMIN,
            None,
        )
    else:
        ctx = TenantContext(tenant_id, project_id)
        document, version = access.released_document(session, ctx, document_id)
        record(
            session,
            tenant_id=tenant_id,
            actor_id=str(user.user_id),
            action="DOCUMENT_DOWNLOADED",
            entity_type="document",
            entity_id=str(document.id),
            after={"project_id": str(project_id), "title": document.title},
            correlation_id=correlation_id_var.get() or "unknown",
        )
        session.commit()
    title, key = document.title, version.storage_key
    try:
        stream = backend(request).open(key)
    except FileNotFoundError:
        raise not_found() from None

    def body() -> Iterator[bytes]:
        with stream:
            yield from iter(lambda: stream.read(CHUNK), b"")

    headers = {
        "Content-Disposition": content_disposition(title),
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox; default-src 'none'",
        "Cross-Origin-Resource-Policy": "same-origin",
    }
    # Never the uploaded type: an HTML or SVG original would otherwise run in the app's origin.
    return StreamingResponse(body(), media_type="application/octet-stream", headers=headers)


@router.delete("/projects/{project_id}/documents/{document_id}", status_code=204)
def delete_document(
    project_id: Project,
    document_id: UUID,
    request: Request,
    user: User,
    session: Db,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> Response:
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        retention.delete_document(session, user, project_id, document_id, _usage(request))
        return Response(status_code=204)
    from sbam_api.ingest import joined  # lazy: import cycle

    joined.delete_document_via_runtime(
        runtime, user, project_id, document_id, _usage(request), idempotency_key
    )
    return Response(status_code=204)


@router.post("/projects/{project_id}/documents/{document_id}/restore", response_model=DocumentOut)
async def restore_document(
    project_id: Project,
    document_id: UUID,
    request: Request,
    user: User,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> DocumentOut:
    sessions = app_sessions(request.app.state)
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        restored = await asyncio.to_thread(_restore, sessions, user, project_id, document_id)
    else:
        from sbam_api.ingest import joined  # lazy: import cycle

        restored = await asyncio.to_thread(
            joined.restore_document_via_runtime,
            runtime,
            user,
            project_id,
            document_id,
            idempotency_key,
        )
    # The file is scanned and parsed again. Handing it to Temporal is best effort, like an upload:
    # if Temporal is down the version waits and the restore stands.
    settings: Settings = request.app.state.settings
    try:
        client = await temporal_client(request)
    except ApiError:
        return restored
    await start_waiting(
        client,
        sessions,
        user.context(project_id),
        correlation_id_var.get() or str(uuid7()),
        with_search_attributes=settings.temporal_search_attributes,
    )
    return restored


def _restore(
    sessions: sessionmaker[Session], user: CurrentUser, project_id: UUID, document_id: UUID
) -> DocumentOut:
    with request_scoped(sessions) as session:
        return retention.restore_document(session, user, project_id, document_id)


IdempotencyKey = Annotated[str | None, Header(min_length=1, max_length=128)]


@router.post(
    "/projects/{project_id}/documents/relevance/rescore",
    status_code=202,
    response_model=RunAccepted,
)
async def rescore_relevance(
    project_id: Project,
    request: Request,
    user: User,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> RunAccepted:
    sessions = app_sessions(request.app.state)
    runtime = runtime_for(request.app.state)
    if runtime is not None:
        from sbam_api.ingest import joined  # lazy: import cycle

        settings = request.app.state.settings
        return RunAccepted(
            run=await joined.rescore_via_runtime(
                runtime, sessions, lambda: temporal_client(request), user, project_id,
                idempotency_key, with_search_attributes=settings.temporal_search_attributes,
            )
        )  # fmt: skip
    if not await asyncio.to_thread(relevance.has_goal, sessions, user, project_id):
        raise relevance.no_goal()
    settings: Settings = request.app.state.settings
    run = await relevance.start_rescore(
        sessions,
        lambda: temporal_client(request),
        user,
        project_id,
        with_search_attributes=settings.temporal_search_attributes,
    )
    return RunAccepted(run=run)


@router.post(
    "/projects/{project_id}/documents/{document_id}/retry",
    status_code=202,
    response_model=RunAccepted,
)
async def retry_document(
    project_id: Project,
    document_id: UUID,
    request: Request,
    user: User,
    idempotency_key: IdempotencyKey = None,
) -> RunAccepted:
    sessions = app_sessions(request.app.state)
    runtime = runtime_for(request.app.state)
    if runtime is None:  # default: the current guarded path
        result = await asyncio.to_thread(
            _retry, sessions, user, project_id, document_id, _usage(request), idempotency_key
        )
    else:
        from sbam_api.ingest import joined  # lazy: import cycle

        result = await asyncio.to_thread(
            joined.retry_document_via_runtime,
            runtime, user, project_id, document_id, _usage(request), idempotency_key,
        )  # fmt: skip
    ctx = user.context(project_id)
    correlation = correlation_id_var.get() or str(uuid7())
    settings: Settings = request.app.state.settings
    run = None
    try:
        client = await temporal_client(request)
        for version_id in result.version_ids:
            if result.replayed:  # the same key was served before: its run, nothing new is started
                run = await asyncio.to_thread(_known_run, sessions, ctx, version_id) or run
                continue
            run = await start_ingestion_run(
                client, sessions, ctx, version_id, correlation,
                with_search_attributes=settings.temporal_search_attributes,
            )  # fmt: skip
            if run is None:
                break
    except OrchestratorUnavailable:
        run = None
    if run is None:
        if not result.replayed:  # nothing started: the document goes back to failed
            if runtime is None:
                await asyncio.to_thread(_undo, sessions, user, project_id, result.version_ids)
            else:
                await asyncio.to_thread(
                    joined.undo_retry_via_runtime, runtime, user, project_id, result.version_ids
                )
        raise OrchestratorUnavailable()
    return RunAccepted(run=run)


def _retry(
    sessions: sessionmaker[Session],
    user: CurrentUser,
    project_id: UUID,
    document_id: UUID,
    usage: retention.DocumentUsage,
    key: str | None,
) -> retention.RetryResult:
    with request_scoped(sessions) as session:
        return retention.retry_document(session, user, project_id, document_id, usage, key)


def _undo(
    sessions: sessionmaker[Session], user: CurrentUser, project_id: UUID, version_ids: list[UUID]
) -> None:
    with request_scoped(sessions) as session:
        retention.undo_retry(session, user, project_id, version_ids)


def _known_run(sessions: sessionmaker[Session], ctx: TenantContext, version_id: UUID) -> Run | None:
    with request_scoped(sessions) as session:
        row = TemporalRunRepository(session, ctx).latest_for_subject(
            SubjectType.DOCUMENT_VERSION.value, version_id
        )
        return to_run(row) if row else None


def hook_secret(
    request: Request, x_tusd_hook_secret: Annotated[str | None, Header()] = None
) -> str:
    """The configured secret, once the caller proved it knows it. Runs before the body is read."""
    expected = _secret(request.app.state.settings)
    supplied = (x_tusd_hook_secret or "").encode()
    if not hmac.compare_digest(supplied, expected.encode()):
        raise ApiError(401, ErrorCode.UNAUTHENTICATED, "Invalid hook secret")
    return expected


@router.post("/internal/tusd/hooks", dependencies=[Depends(internal)])
async def tusd_hook(
    request: Request, _hook: Annotated[str, Depends(hook_secret)]
) -> dict[str, object]:
    sessions = app_sessions(request.app.state)
    secret = _token_key(request.app.state.settings)  # checks upload tokens and proofs, not the hook
    try:
        hook = tusd.HookRequest.model_validate_json(await request.body())
    except ValidationError:
        raise ApiError(
            422, ErrorCode.VALIDATION_ERROR, "Invalid hook request", "Not a tusd hook request."
        ) from None
    correlation = correlation_id_var.get() or str(uuid7())
    upload = hook.event.upload
    if hook.type == "pre-create":
        return await asyncio.to_thread(_pre_create, sessions, secret, upload, correlation)
    if hook.type == "post-finish":
        await _post_finish(request, sessions, secret, upload, correlation)
    return tusd.accept()


@contextmanager
def _webhook_session(sessions: sessionmaker[Session], tenant_id: UUID | None) -> Iterator[Session]:
    """The webhook's database session. Routed: the DERIVED tenant's own restricted JOB principal
    (RLS confines every statement to it; there is no tenant from the caller, none means refuse).
    Not routed: the request session as before."""
    if not isinstance(sessions, RoutedSessions):
        with request_scoped(sessions) as session:
            yield session
        return
    if tenant_id is None:
        raise PrincipalUnavailableError("the upload webhook needs a tenant derived from its proof")
    session = sessions.for_tenant(tenant_id, PrincipalPurpose.JOB)
    session.info["tenant_id"] = tenant_id
    try:
        yield session
    finally:
        session.close()


def _pre_create(
    sessions: sessionmaker[Session], secret: str, upload: tusd.HookUpload, correlation: str
) -> dict[str, object]:
    checked = service.precheck(secret, upload.meta_data, upload.size, upload.size_is_deferred)
    if isinstance(checked, service.Decision):  # refused before any database access
        return tusd.reject(
            checked.status, checked.code or ErrorCode.FORBIDDEN, checked.detail, correlation
        )
    with _webhook_session(sessions, checked.tenant_id) as session:
        decision = service.pre_create(
            session, secret, upload.meta_data, upload.size, upload.size_is_deferred
        )
    if decision.code is not None:
        return tusd.reject(decision.status, decision.code, decision.detail, correlation)
    return tusd.accept(decision.upload_id, decision.metadata)


def _register(
    sessions: sessionmaker[Session], request: Request, secret: str, upload: tusd.HookUpload
) -> service.Registered | None:
    settings: Settings = request.app.state.settings
    tenant_id = service.finish_tenant(secret, upload.id, upload.meta_data)
    if tenant_id is None and isinstance(sessions, RoutedSessions):
        return None  # not a genuine tenant-bound capability: nothing is read or written
    with _webhook_session(sessions, tenant_id) as session:
        return service.post_finish(
            session,
            backend(request),
            secret,
            Path(settings.storage_root) / STAGING,
            upload.id,
            upload.meta_data,
            upload.offset,
            upload.size,
        )


async def _post_finish(
    request: Request,
    sessions: sessionmaker[Session],
    secret: str,
    upload: tusd.HookUpload,
    correlation: str,
) -> None:
    registered = await asyncio.to_thread(_register, sessions, request, secret, upload)
    if registered is None:
        return
    # The version is registered. Handing it to Temporal is best effort: if Temporal is down the
    # version waits and the upload still succeeds (E4.2-T10).
    settings: Settings = request.app.state.settings
    ctx = TenantContext(registered.tenant_id, registered.project_id)
    try:
        client = await temporal_client(request)
    except ApiError:
        return
    # This also starts the version that was just registered (it is waiting too). Under routing the
    # tail runs on the DERIVED tenant's JOB login (the hook has no tenant of its own, so a plain
    # request session refuses): `worker_tenant_scope` is the one way to say so.
    with worker_tenant_scope(registered.tenant_id):
        await start_waiting(
            client,
            sessions,
            ctx,
            correlation,
            with_search_attributes=settings.temporal_search_attributes,
        )
