# ruff: noqa: E501
"""The `scan_and_import_masters` activity (#609, N-02b option (a)): clamd scan, parse and write of a
masters workbook or a master document, off the request thread.

The API stored the bytes unscanned under the scan's own storage scope and wrote
`MASTERS_SCAN_ACCEPTED` (`sbam_api.masters.scans`). This activity then runs the same code the
synchronous routes run, `masters.importer.import_workbook` and `masters.documents.attach`, so the
result, the refusals and the audit rows of today are unchanged:

  * a refusal the file earns (infected = `MALWARE` and quarantine, `STRUCTURE_MISMATCH`,
    `UNSUPPORTED_TYPE`, `FILE_TOO_LARGE`, ...) ends the scan FAILED with that problem. It is stored
    as `MASTERS_SCAN_FAILED`, and the activity returns normally: the answer would not change;
  * a failure that is not the file's (clamd down or the bulkhead full, storage unavailable: a 503)
    is raised, so Temporal retries it with backoff. After the last attempt the workflow calls
    `fail_masters_scan`: FAILED with `SCAN_UNAVAILABLE`, "nothing was imported";
  * success is stored as `MASTERS_SCAN_DONE`: an IMPORT's `ImportReport` as a JSON file in the
    scan's scope, a DOCUMENT's id and whether it is new. A retry finds the outcome and returns it.

The bytes are removed from storage once an outcome is stored. Nothing here logs file names or
content.
"""

import json
import uuid
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, cast

from sbam_api.audit.repository import entity_history, record
from sbam_api.core.auth import ROLE_ADMIN, CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.core.job_command import JobRefusedError, JobRunRef, run_job_activity
from sbam_api.core.logging import correlation_id_var
from sbam_api.masters import documents, importer
from sbam_api.masters.scans import (
    DONE,
    ENTITY,
    FAILED,
    OUTCOMES,
    TENANT_SCOPE_PROJECT,
    run_ref,
)
from sbam_api.scan.clamd import ClamdSettings
from sbam_api.state_machine.service import SYSTEM_ACTOR_ID
from sbam_api.storage.base import Kind, StorageBackend, StorageScope
from sbam_api.storage.factory import make_backend
from sbam_contracts.api import ErrorCode, FieldError
from sbam_contracts.documents import ScanStatus
from sbam_contracts.masters_api import ParseStatus
from sbam_contracts.masters_scan import (
    MastersScanInput,
    MastersScanKind,
    MastersScanResult,
    MastersScanState,
)
from sbam_contracts.runs import TaskQueue
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from temporalio import activity
from temporalio.exceptions import ApplicationError

from sbam_workers import mirror
from sbam_workers.registry import activity_for
from sbam_workers.settings import WorkerSettings

NOT_FOUND = "NotFound"  # the stored bytes are gone: retrying cannot bring them back
UNAVAILABLE = "ScanUnavailable"  # clamd, the bulkhead or storage said no: retry with backoff
PERMANENT = frozenset({NOT_FOUND})
OUTCOME_KEY = "outcome"  # the audit row's idempotency key: one outcome per scan
VERDICT = "MASTERS_SCAN_VERDICT"  # the scan phase's result, so a replay after a crash cannot lose an infected verdict


@dataclass(frozen=True)
class ClamdAt:
    clamav_host: str
    clamav_port: int
    clamav_timeout: float


@dataclass(frozen=True)
class JobAuthority:
    """Routing ON: every database step of a project-scoped scan runs under the run's job grant
    (`core.job_command.run_job_activity`), through `RoutedSessions.for_tenant(tenant, JOB)`."""

    sessions: Any


@dataclass(frozen=True)
class ScanDeps:
    sessions: sessionmaker[Session]
    storage: StorageBackend
    clamd: ClamdSettings
    job: JobAuthority | None = None


def _user(inp: MastersScanInput) -> CurrentUser:
    """The Admin who made the request, as the importer wants them. The role is not checked here:
    the route did that before it accepted the scan."""
    return CurrentUser(
        user_id=inp.user_id,
        keycloak_sub=inp.keycloak_sub,
        tenant_id=inp.tenant_id,
        roles=frozenset({ROLE_ADMIN}),
    )


def _result(inp: MastersScanInput, after: dict[str, Any], failed: bool) -> MastersScanResult:
    if failed:
        return MastersScanResult(
            scan_id=inp.scan_id, state=MastersScanState.FAILED, code=ErrorCode(after["code"])
        )
    document_id = after.get("document_id")
    return MastersScanResult(
        scan_id=inp.scan_id,
        state=MastersScanState.DONE,
        document_id=uuid.UUID(document_id) if document_id else None,
        parse_pending=bool(after.get("parse_pending")),
    )


def _existing(session: Session, inp: MastersScanInput) -> MastersScanResult | None:
    for row in reversed(entity_history(session, inp.tenant_id, ENTITY, str(inp.scan_id))):
        if row.action in OUTCOMES:
            return _result(inp, row.after or {}, row.action == FAILED)
    return None


def _outcome(
    session: Session, inp: MastersScanInput, action: str, after: dict[str, Any]
) -> MastersScanResult:
    """Store the outcome (once per scan) and return it."""
    try:
        record(
            session,
            tenant_id=inp.tenant_id,
            actor_id=SYSTEM_ACTOR_ID,
            action=action,
            entity_type=ENTITY,
            entity_id=str(inp.scan_id),
            after=after,
            correlation_id=inp.correlation_id,
            idempotency_key=OUTCOME_KEY,
        )
        session.commit()
    except IntegrityError:  # an earlier attempt stored it first: that one stands
        session.rollback()
        found = _existing(session, inp)
        if found is not None:
            return found
        raise
    return _result(inp, after, action == FAILED)


def _problem_after(error: ApiError) -> dict[str, Any]:
    return {
        "status": error.status,
        "code": error.code.value,
        "title": error.title,
        "detail": error.detail,
        "errors": [e.model_dump(mode="json") for e in error.errors],
    }


def _failure(session: Session, inp: MastersScanInput, error: ApiError) -> MastersScanResult:
    return _outcome(session, inp, FAILED, _problem_after(error))


def _store_outcome(
    session: Session, inp: MastersScanInput, action: str, after: dict[str, Any]
) -> None:
    """The outcome row, flushed and NOT committed: the job-fenced write commits it with the import."""
    record(
        session,
        tenant_id=inp.tenant_id,
        actor_id=SYSTEM_ACTOR_ID,
        action=action,
        entity_type=ENTITY,
        entity_id=str(inp.scan_id),
        after=after,
        correlation_id=inp.correlation_id,
        idempotency_key=OUTCOME_KEY,
    )


def _forget(deps: ScanDeps, inp: MastersScanInput) -> None:
    deps.storage.delete(inp.pending_key)  # a missing key is fine


def _report_scope(inp: MastersScanInput) -> StorageScope:
    return StorageScope(inp.tenant_id, inp.masters_project_id or TENANT_SCOPE_PROJECT, inp.scan_id)


def _ref(inp: MastersScanInput) -> JobRunRef:
    workflow, run = run_ref(inp.scan_id)
    return JobRunRef(inp.tenant_id, workflow, run)


def _refused(deps: ScanDeps, inp: MastersScanInput) -> MastersScanResult:
    """The run's authority is gone (the origin admin or the project lost it, the grant was revoked or expired): the
    scan ends FAILED. Nothing was read, scanned or written."""
    error = ApiError(403, ErrorCode.FORBIDDEN, "The upload is no longer authorized")
    with deps.sessions() as session:
        result = _failure(session, inp, error)
    _forget(deps, inp)
    return result


def _verdict_after(deps: ScanDeps, inp: MastersScanInput) -> dict[str, Any] | None:
    with deps.sessions() as session:
        for row in reversed(entity_history(session, inp.tenant_id, ENTITY, str(inp.scan_id))):
            if row.action == VERDICT:
                return dict(row.after or {})
    return None


def _fenced_import(
    deps: ScanDeps, inp: MastersScanInput, data: bytes, user: CurrentUser
) -> MastersScanResult:
    """S then W of a project-scoped IMPORT, each ONE job activity (`run_job_activity`).

    S authorizes (journaled) and scans: an infected or oversize file is a VERDICT row committed with its quarantine
    evidence. W parses and writes under the grant held to commit, with the DONE outcome in the same transaction.
    A file-earned refusal ends FAILED outside the fence; clamd or storage unavailable (503) is a retry.
    """
    from sbam_api.core.joined_command import JoinedBusinessSession

    if deps.job is None:  # guarded by the caller
        raise ApplicationError("job authority missing", type=UNAVAILABLE)
    job, ref = deps.job.sessions, _ref(inp)
    scope = StorageScope(inp.tenant_id, inp.masters_project_id or TENANT_SCOPE_PROJECT)

    def scan(session: Session) -> ApiError | None:
        problem: ApiError | None = None
        try:
            # The importer uses the standard Session API; the joined wrapper preserves that API
            # while adding the command's before-commit guard.
            importer.scan_workbook(
                cast(Session, JoinedBusinessSession(session)),
                user,
                deps.clamd,
                deps.storage,
                scope,
                data,
            )
        except ApiError as exc:
            if exc.status == 503:
                raise
            problem = exc
        record(
            session,
            tenant_id=inp.tenant_id,
            actor_id=SYSTEM_ACTOR_ID,
            action=VERDICT,
            entity_type=ENTITY,
            entity_id=str(inp.scan_id),
            after=_problem_after(problem) if problem is not None else {"clean": True},
            correlation_id=inp.correlation_id,
        )
        return problem

    try:
        scanned = run_job_activity(job, ref, "scan", scan, payload=[inp.sha256])
        if scanned.replayed:
            after = _verdict_after(deps, inp)
            if after is None:
                raise ApplicationError("scan verdict missing", type=UNAVAILABLE)
            problem = None if after.get("clean") else _error_from(after)
        else:
            problem = scanned.value
    except JobRefusedError:
        return _refused(deps, inp)
    except ApiError as exc:
        if exc.status == 503:
            raise ApplicationError(exc.code.value, type=UNAVAILABLE) from None
        raise
    if problem is not None:
        with deps.sessions() as session:
            result = _failure(session, inp, problem)
        _forget(deps, inp)
        return result

    def write(session: Session) -> dict[str, Any]:
        wrapped = JoinedBusinessSession(session)
        after = _import(deps, wrapped, user, inp, data, scanned=True)  # type: ignore[arg-type]
        _store_outcome(session, inp, DONE, after)
        return after

    try:
        written = run_job_activity(job, ref, "write", write, payload=[inp.sha256])
    except JobRefusedError:
        return _refused(deps, inp)
    except IntegrityError:  # an earlier attempt stored the outcome first: that one stands
        found = _existing_for(deps, inp)
        if found is not None:
            _forget(deps, inp)
            return found
        raise
    except ApiError as exc:
        if exc.status == 503:
            raise ApplicationError(exc.code.value, type=UNAVAILABLE) from None
        with deps.sessions() as session:
            result = _failure(session, inp, exc)
        _forget(deps, inp)
        return result
    _forget(deps, inp)
    if written.replayed:
        found = _existing_for(deps, inp)
        if found is None:
            raise ApplicationError("write outcome missing", type=UNAVAILABLE)
        return found
    if written.value is None:
        raise ApplicationError("write result missing", type=UNAVAILABLE)
    return _result(inp, written.value, False)


def _fenced_attach(
    deps: ScanDeps, inp: MastersScanInput, data: bytes, user: CurrentUser
) -> MastersScanResult:
    """A project-scoped DOCUMENT attach as ONE job activity under the run's grant (after the journaled authorize).

    The grant is captured BEFORE the scan, so a revoked run never reaches clamd; it is held to commit, so the scan,
    the quarantine evidence or the document row and the outcome commit together. A file-earned refusal (infected,
    unsupported, too large) is returned as a value: its evidence and a VERDICT row commit, then the FAILED outcome is
    stored outside the fence. clamd or storage unavailable (503) rolls back and retries. No scan verdict is
    stored as SCAN_FAILED (never a pass), exactly as the synchronous attach."""
    from sbam_api.core.joined_command import JoinedBusinessSession

    if deps.job is None:  # guarded by the caller
        raise ApplicationError("job authority missing", type=UNAVAILABLE)

    def attach(session: Session) -> ApiError | dict[str, Any]:
        try:
            after = _attach(deps, JoinedBusinessSession(session), user, inp, data)  # type: ignore[arg-type]
        except ApiError as exc:
            if exc.status == 503:
                raise
            record(
                session,
                tenant_id=inp.tenant_id,
                actor_id=SYSTEM_ACTOR_ID,
                action=VERDICT,
                entity_type=ENTITY,
                entity_id=str(inp.scan_id),
                after=_problem_after(exc),
                correlation_id=inp.correlation_id,
            )
            return exc
        _store_outcome(session, inp, DONE, after)
        return after

    try:
        done = run_job_activity(
            deps.job.sessions, _ref(inp), "attach", attach, payload=[inp.sha256]
        )
    except JobRefusedError:
        return _refused(deps, inp)
    except IntegrityError:  # an earlier attempt stored the outcome first: that one stands
        found = _existing_for(deps, inp)
        if found is not None:
            _forget(deps, inp)
            return found
        raise
    except ApiError as exc:
        if exc.status == 503:
            raise ApplicationError(exc.code.value, type=UNAVAILABLE) from None
        raise
    _forget(deps, inp)
    problem: ApiError | None
    if done.replayed:
        found = _existing_for(deps, inp)
        if found is not None:
            return found
        verdict = _verdict_after(deps, inp)
        if verdict is None or verdict.get("clean"):
            raise ApplicationError("attach outcome missing", type=UNAVAILABLE)
        problem = _error_from(verdict)
    elif isinstance(done.value, ApiError):
        problem = done.value
    else:
        if done.value is None:
            raise ApplicationError("attach result missing", type=UNAVAILABLE)
        return _result(inp, done.value, False)
    with deps.sessions() as session:
        return _failure(session, inp, problem)


def _existing_for(deps: ScanDeps, inp: MastersScanInput) -> MastersScanResult | None:
    with deps.sessions() as session:
        return _existing(session, inp)


def _error_from(after: dict[str, Any]) -> ApiError:
    return ApiError(
        int(after["status"]),
        ErrorCode(after["code"]),
        str(after["title"]),
        after.get("detail"),
        errors=[FieldError.model_validate(e) for e in after.get("errors", [])],
    )


def scan_and_import(deps: ScanDeps, inp: MastersScanInput) -> MastersScanResult:
    with deps.sessions() as session:
        found = _existing(session, inp)
    if found is not None:  # an activity retry after the outcome was stored
        _forget(deps, inp)
        return found
    correlation_id_var.set(inp.correlation_id)  # the audit rows the importer writes carry it
    job_scoped = (
        deps.job is not None
    )  # project-scoped AND tenant-wide runs (migration 0110 tenant-scope grants)
    if job_scoped and deps.job is not None:
        try:  # FIRST: the run's authority, journaled; a refusal reads, scans and writes nothing
            run_job_activity(
                deps.job.sessions,
                _ref(inp),
                "authorize",
                lambda _s: None,
                payload=[str(inp.scan_id)],
            )
        except JobRefusedError:
            return _refused(deps, inp)
    try:
        data = deps.storage.get(inp.pending_key)
    except FileNotFoundError:
        raise ApplicationError(
            "the stored upload is gone", type=NOT_FOUND, non_retryable=True
        ) from None
    user = _user(inp)
    if job_scoped and inp.kind is MastersScanKind.IMPORT:
        return _fenced_import(deps, inp, data, user)
    if job_scoped and inp.kind is MastersScanKind.DOCUMENT:
        return _fenced_attach(deps, inp, data, user)
    with deps.sessions() as session:
        try:
            if inp.kind is MastersScanKind.IMPORT:
                after = _import(deps, session, user, inp, data)
            else:
                after = _attach(deps, session, user, inp, data)
        except ApiError as exc:
            session.rollback()
            if (
                exc.status == 503
            ):  # not the file's fault: Temporal retries, then the workflow gives up
                raise ApplicationError(exc.code.value, type=UNAVAILABLE) from None
            result = _failure(session, inp, exc)
        else:
            result = _outcome(session, inp, DONE, after)
    _forget(deps, inp)
    return result


def _import(
    deps: ScanDeps,
    session: Session,
    user: CurrentUser,
    inp: MastersScanInput,
    data: bytes,
    *,
    scanned: bool = False,
) -> dict[str, Any]:
    if inp.mode is None:
        raise ApiError(422, ErrorCode.VALIDATION_ERROR, "The import has no mode")
    report = importer.import_workbook(
        session,
        user,
        deps.clamd,
        deps.storage,
        inp.filename,
        data,
        inp.mode,
        inp.masters_project_id,
        commit=False,  # DF-15: committed with the DONE outcome in `_outcome`, as one transaction
        scanned=scanned,
    )
    stored = deps.storage.put(
        json.dumps(report.model_dump(mode="json")).encode(),
        _report_scope(inp),
        Kind.DERIVED,
        "application/json",
    )
    return {"report_key": stored.storage_key, "sha256": report.sha256}


def _attach(
    deps: ScanDeps, session: Session, user: CurrentUser, inp: MastersScanInput, data: bytes
) -> dict[str, Any]:
    done = documents.attach(
        session,
        user,
        deps.clamd,
        deps.storage,
        inp.filename,
        data,
        inp.masters_project_id,
        inp.master_type,
    )
    row = done.document
    return {
        "document_id": str(row.id),
        "created": done.created,
        "parse_pending": (
            row.scan_status == ScanStatus.CLEAN.value
            and row.parse_status == ParseStatus.PENDING.value
        ),
    }


def fail_for(deps: ScanDeps, inp: MastersScanInput) -> MastersScanResult:
    """The workflow gives up (the retries are used up): the scan is FAILED, as the synchronous
    route would have answered, and the stored bytes go."""
    error = documents.scan_unavailable()
    with deps.sessions() as session:
        found = _existing(session, inp)
        result = found if found is not None else _failure(session, inp, error)
    _forget(deps, inp)
    return result


@lru_cache(maxsize=1)
def _deps() -> ScanDeps:
    settings = WorkerSettings()  # type: ignore[call-arg]  # values come from the environment
    clamd = ClamdAt(settings.clamav_host, settings.clamav_port, settings.clamav_timeout_seconds)
    sessions = mirror.sessions()
    job = JobAuthority(sessions) if settings.db_routing == "on" else None
    return ScanDeps(sessions=sessions, storage=make_backend(settings), clamd=clamd, job=job)


@activity_for(TaskQueue.INGEST)
@activity.defn(name="scan_and_import_masters")
def scan_and_import_masters(inp: MastersScanInput) -> MastersScanResult:
    return scan_and_import(_deps(), inp)


@activity_for(TaskQueue.INGEST)
@activity.defn(name="fail_masters_scan")
def fail_masters_scan(inp: MastersScanInput) -> MastersScanResult:
    return fail_for(_deps(), inp)
