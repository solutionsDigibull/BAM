"""Activity of `CleanupAbandonedUploads` (E4.12): remove the leftovers of unfinished uploads.

The work itself is `sbam_api.ingest.cleanup.cleanup_abandoned_uploads` (staged files, old
reservation rows, an orphan report, one audit row). The staging directory is
`<STORAGE_ROOT>/uploads`, on the volume only the ingest worker mounts; `configure()` replaces it in
tests.
"""

import logging
from datetime import datetime
from pathlib import Path
from uuid import UUID

from sbam_api.ingest.cleanup import cleanup_abandoned_uploads
from sbam_api.ingest.rules import STAGING
from sbam_contracts.documents import CleanupResult
from sbam_contracts.runs import TaskQueue
from sqlalchemy.orm import Session
from temporalio import activity
from temporalio.exceptions import ApplicationError

from sbam_workers import mirror
from sbam_workers.registry import activity_for
from sbam_workers.settings import WorkerSettings

log = logging.getLogger("sbam_workers.cleanup")

_staging_dir: Path | None = None


def configure(staging_dir: Path | None = None) -> None:
    """Use this staging directory (tests). Otherwise `<STORAGE_ROOT>/uploads` from the settings."""
    global _staging_dir
    _staging_dir = staging_dir


def _staging() -> Path:
    if _staging_dir is not None:
        return _staging_dir
    root = WorkerSettings().storage_root  # type: ignore[call-arg]
    if root is None:  # retrying cannot fix a missing setting
        raise ApplicationError(
            "STORAGE_ROOT is not set", type="StorageNotConfigured", non_retryable=True
        )
    return root / STAGING


def _cleanup_routed(
    settings: WorkerSettings, staging: Path, as_of: datetime, correlation: str
) -> CleanupResult:
    """Reservations: one restricted JOB session per tenant. Orphans: ONE discovery through the
    reviewed platform routine (all tenants' reservations), reported and never deleted."""
    from sbam_api.db.platform_access import PlatformJobs
    from sbam_api.db.platform_jobs import run_per_tenant
    from sbam_api.ingest.cleanup import count_orphans

    def work(tenant: UUID | None, session: Session) -> CleanupResult:
        return cleanup_abandoned_uploads(
            session, staging, as_of, correlation, tenant, scan_orphans=False
        )

    def combine(a: CleanupResult, b: CleanupResult) -> CleanupResult:
        return CleanupResult(
            files_removed=a.files_removed + b.files_removed,
            rows_deleted=a.rows_deleted + b.rows_deleted,
            orphans=0,
            failed=a.failed + b.failed,
        )

    total = run_per_tenant(
        mirror.sessions(), "abandoned upload cleanup", work, combine, CleanupResult()
    )
    if settings.platform_jobs_config is None:
        raise ApplicationError("platform jobs not configured", type="PlatformUnavailable")
    platform = PlatformJobs.from_config(settings.platform_jobs_config)
    try:
        total.orphans = count_orphans(platform.known_upload_ids, staging, as_of)
    finally:
        platform.close()
    return total


@activity_for(TaskQueue.INGEST)
@activity.defn(name="cleanup_abandoned_uploads")
def run_cleanup(as_of: datetime) -> CleanupResult:
    """`as_of` is the workflow clock (workflow.now()), so a retry judges the same moment."""
    correlation = f"cleanup-{activity.info().workflow_run_id}"
    staging = _staging()
    # `configure()` (tests, scripts) selects the plain session and needs no settings. In a worker
    # the settings are REQUIRED: missing ones raise; there is no fallback to the legacy path.
    settings = None if _staging_dir is not None else WorkerSettings()  # type: ignore[call-arg]
    if settings is not None and settings.db_routing == "on":
        result = _cleanup_routed(settings, staging, as_of, correlation)
    else:
        with mirror.sessions()() as session:
            result = cleanup_abandoned_uploads(session, staging, as_of, correlation)
    log.info("abandoned uploads cleaned: %s", result.model_dump())
    return result
