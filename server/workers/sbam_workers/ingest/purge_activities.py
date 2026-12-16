"""Activities of `PurgeDeleted` (E4.9): find the due documents, purge one document.

`purge_document` is one activity per document, so one failing document (storage down) never blocks
the others, and Temporal retries just that one. The work itself is
`sbam_api.ingest.retention.purge_document`: idempotent, and it re-checks under the row lock that the
document is still deleted and due, so a document restored after it was selected is left alone.

Bar 2: `PurgeDeleted` is a single daily system run spanning every tenant, not a per-tenant customer
job, so it has no customer-started run grant to re-judge at write time. `list_purgeable_documents`
mints a `purge_deleted` system grant (`mint_system_grant`, TENANT_DURABLE) for each distinct tenant
it lists this round, keyed on a deterministic per-(tenant, round) run id (`purge_round_run_id`);
`purge_document` then commits under that same grant via `fenced_rerun`. A tenant whose grant fails
to mint (suspended, not ACTIVE) simply has nothing to capture later: its documents refuse with 0
writes that round, same as a genuinely revoked run. A new round mints a fresh grant, so nothing
needs renewing.

The storage backend and the cleanup of derivatives are module-level seams: `configure()` in
tests, the worker settings and `retention.DerivedFiles` otherwise. The document's Cognee items are
removed before this, on the knowledge queue (`knowledge.purge`, #449).
"""

import logging
import threading
from datetime import datetime
from uuid import UUID

from sbam_api.core.job_command import JobRefusedError
from sbam_api.core.job_grants import mint_system_grant
from sbam_api.db.platform_jobs import run_per_tenant
from sbam_api.db.routing import worker_tenant_scope
from sbam_api.ingest import retention
from sbam_api.ingest.repository import due_for_purge
from sbam_api.storage.base import StorageBackend
from sbam_api.storage.factory import make_backend
from sbam_contracts.documents import PurgeOutcome, PurgeRequest, PurgeTarget
from sbam_contracts.runs import TaskQueue, purge_round_run_id
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker
from temporalio import activity
from temporalio.exceptions import ApplicationError

from sbam_workers import mirror
from sbam_workers.fenced import fenced_rerun
from sbam_workers.registry import activity_for
from sbam_workers.settings import WorkerSettings

log = logging.getLogger(__name__)

__all__ = ["activity", "configure", "list_purgeable_documents", "purge_document", "retention"]

LIST_LIMIT = 100  # documents per round; the workflow asks again until none are left
PURGE_MAX_SECONDS = 3600  # the `purge_deleted` scope maximum (job_system_scopes)

_lock = threading.Lock()
_storage: StorageBackend | None = None
_cleanup: retention.PurgeCleanup = retention.DerivedFiles()  # #449; Cognee: knowledge queue


def configure(
    storage: StorageBackend | None = None, cleanup: retention.PurgeCleanup | None = None
) -> None:
    """Use this storage / cleanup (tests, and the knowledge module once it owns derivatives)."""
    global _storage, _cleanup
    if storage is not None:
        _storage = storage
    if cleanup is not None:
        _cleanup = cleanup


def _backend() -> StorageBackend:
    global _storage
    with _lock:
        if _storage is None:
            try:
                _storage = make_backend(WorkerSettings())  # type: ignore[call-arg]
            except ValueError as exc:  # no STORAGE_ROOT / S3_BUCKET: retrying cannot fix it
                raise ApplicationError(
                    str(exc), type="StorageNotConfigured", non_retryable=True
                ) from exc
        return _storage


def _merge_candidates(found: list[PurgeTarget], more: list[PurgeTarget]) -> list[PurgeTarget]:
    """Merge two tenants' candidates: by document id (the order `due_for_purge` uses), capped
    at `LIST_LIMIT`. A document cut here is neither purged nor failed, so the next round lists it.
    """
    return sorted(found + more, key=lambda t: t.document_id)[:LIST_LIMIT]


def _mint_purge_grant(session: Session, tenant_id: UUID, round: int) -> None:
    """Bar 2: this tenant's grant for this round, under the same per-tenant session its candidates
    were just read with - no second session open. A refusal here (tenant suspended, no fence) is
    not raised: the tenant's documents simply find no grant later and refuse there, with 0 writes -
    the same outcome as a genuinely revoked run. Called outside a real activity execution (a direct
    unit/PG test of the listing): same, nothing to mint against, skip quietly."""
    try:
        workflow_id = activity.info().workflow_id
    except RuntimeError:  # "not in an activity" - activity.info()'s own documented contract
        return
    if not workflow_id:
        return
    try:
        mint_system_grant(
            session,
            tenant_id,
            "purge_deleted",
            None,
            workflow_id,
            str(purge_round_run_id(tenant_id, round)),
            PURGE_MAX_SECONDS,
        )
        session.commit()
    except (DBAPIError, JobRefusedError):
        session.rollback()
        log.warning("purge grant refused for tenant %s round %s", tenant_id, round)


def list_due_targets(
    sessions: sessionmaker[Session], as_of: datetime, exclude: list[str], round: int = 0
) -> list[PurgeTarget]:
    """Soft-deleted documents whose `purge_after` is at or before `as_of`, over all bound tenants.

    Platform job (no tenant of its own): under fixed-LOGIN routing there is no cross-tenant session,
    so it asks each bound tenant through that tenant's own JOB principal (RLS confines each read to
    that tenant) and merges the answers (`run_per_tenant`). Unrouted it is one plain read, unfenced
    (no bound tenant to mint a grant for - matches `fenced_rerun`'s own unrouted dev/test pass-
    through). A tenant with candidates this round also gets its Bar-2 grant minted here."""
    excluded = [UUID(x) for x in exclude]

    def work(tenant: UUID | None, session: Session) -> list[PurgeTarget]:
        targets = [
            PurgeTarget(tenant_id=d.tenant_id, project_id=d.project_id, document_id=d.id)
            for d in due_for_purge(session, as_of, LIST_LIMIT, excluded)
        ]
        if tenant is not None and targets:
            _mint_purge_grant(session, tenant, round)
        return targets

    return run_per_tenant(sessions, "purge candidate listing", work, _merge_candidates, [])


@activity_for(TaskQueue.INGEST)
@activity.defn(name="list_purgeable_documents")
def list_purgeable_documents(
    as_of: datetime, exclude: list[str], round: int = 0
) -> list[PurgeTarget]:
    """Soft-deleted documents of every tenant whose `purge_after` is at or before `as_of`."""
    return list_due_targets(mirror.sessions(), as_of, exclude, round)


@activity_for(TaskQueue.INGEST)
@activity.defn(name="purge_document")
def purge_document(req: PurgeRequest) -> PurgeOutcome:
    from sbam_api.versioning.usage import FrozenDocumentUsage  # see ingest/router.py `_usage`

    info = activity.info()
    purge = retention.PurgeContext(
        storage=_backend(),
        cleanup=_cleanup,
        correlation_id=f"purge-{info.workflow_run_id}",
        usage=FrozenDocumentUsage(),
    )

    def business(session: Session) -> PurgeOutcome:
        return retention.purge_document(session, req.target, req.as_of, purge)

    # The tenant is nested under `target`, so TenantScopeInterceptor (flat `tenant_id` attributes
    # only) sets no scope for this activity: open it here from the verified request tenant.
    with worker_tenant_scope(req.target.tenant_id):
        run_id = purge_round_run_id(req.target.tenant_id, req.round)
        return fenced_rerun(
            mirror.sessions(),
            req.target.tenant_id,
            run_id,
            f"purge:{req.target.document_id}",
            [req.round],
            business,
        )
