"""Masters engine (TD §7.3, E3.2). The router only maps HTTP onto these.

* The tenant comes from the token (`user.context()`); another tenant's entry, project or snapshot is
  a 404 like a missing one.
* Admins create ORGANIZATION / RULES / AGENTS / SKILLS / TOOLING entries. FILETYPE (and README) come
  only from the super-admin workbook import (E3.3): 403 here.
* The payload is validated by the type's Masters 0.3 model (no extra keys; errors at
  `payload.<field>`). The id column (`Org ID`, `Rule ID`, ...) is the stable id and the row label;
  `status` comes from the Status column on Rules and Tools, and the other masters keep theirs.
* A version is never changed: a new payload is version n+1 (`If-Match` = the entry's ETag). A stale
  ETag, or losing the race on (entry, version), answers 409 VERSION_CONFLICT. The stable id can't
  change in a new version; a different id is a different entry.
* Every create and version is audited with the entry and version ids.
* A blank id column gets the next server-assigned id (`next_id`, #782). Retiring an entry is the
  only delete: its status becomes RETIRED, nothing is removed, and the list hides it by default.
* Context outdated (T07): `context_outdated()` compares a stored snapshot with what the project
  would pin now. The Knowledge module calls it to mark its versions OUTDATED; nothing starts a run.
"""

import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from pydantic import ValidationError
from sbam_contracts.api import ErrorCode, FieldError
from sbam_contracts.masters import ADMIN_EDITABLE, MasterIdentity, MasterStatus, MasterType
from sbam_contracts.masters_api import (
    InclusionReport,
    MasterEntryCreate,
    MasterVersionCreate,
    SnapshotDocument,
    SnapshotEntry,
)
from sbam_contracts.masters_v03 import ID_KEY, MasterPayloadV03, id_prefix, status_of
from sbam_contracts.masters_workbook import ID_HEADER, ID_LABEL, PAYLOAD_MODELS, row_identity
from sbam_contracts.projects import ProjectStatus
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from sbam_api.audit.repository import record
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError, etag, not_found
from sbam_api.core.logging import correlation_id_var
from sbam_api.db.repository import StaleRowVersion
from sbam_api.masters.context import Version, build_master_context
from sbam_api.masters.models import MasterEntry, MasterEntryVersion, MasterSnapshot
from sbam_api.masters.pins import pinned_documents
from sbam_api.masters.repository import MasterEntryRepository
from sbam_api.masters.snapshot import Candidate, resolve, snapshot_hash
from sbam_api.projects.models import Project
from sbam_api.projects.repository import ProjectRepository
from sbam_api.storage import Kind, StorageBackend, StorageScope


def version_conflict() -> ApiError:
    return ApiError(
        409, ErrorCode.VERSION_CONFLICT, "Another version was saved first", "Reload the entry."
    )


def _invalid(errors: list[FieldError]) -> ApiError:
    return ApiError(422, ErrorCode.VALIDATION_ERROR, "Invalid master entry", errors=errors)


def _not_editable(master_type: MasterType) -> ApiError:
    """FILETYPE is frozen (O-23, E3.7-T03): FILETYPE_FROZEN. Anything else: FORBIDDEN."""
    return ApiError(
        403,
        ErrorCode.FILETYPE_FROZEN if master_type == MasterType.FILETYPE else ErrorCode.FORBIDDEN,
        "This master is read-only here",
        f"{master_type.value} changes only through the super-admin workbook import.",
    )


def _repo(session: Session, user: CurrentUser) -> MasterEntryRepository:
    return MasterEntryRepository(session, user.context())


def _correlation() -> str:
    return correlation_id_var.get() or "unknown"


@contextmanager
def conflict_scope(
    session: Session,
    in_command: bool,
    factory: Callable[[], ApiError],
    catch: tuple[type[Exception], ...] = (IntegrityError, StaleRowVersion),
) -> Iterator[None]:
    """A lost write race is the precise 409 `factory()` builds, in both execution paths.

    Direct path: the original `rollback()` then raise (its root is not nested, which the request
    write guard needs). Joined command (`in_command`): the writes run in a SAVEPOINT and the
    refusal is raised from inside the business callback (the command refuses `rollback()`, and an
    escaped IntegrityError would be a 503); the outer joined transaction stays usable."""
    if not in_command:
        try:
            yield
        except catch:
            session.rollback()
            raise factory() from None
        return
    try:
        with session.begin_nested():
            yield
    except catch:
        raise factory() from None


@contextmanager
def operation_correlation(operation: str) -> Iterator[None]:
    """The joined command's operation id as the audit rows' correlation id (instead of the
    request's), so a business audit row and the command's own row share one id."""
    token = correlation_id_var.set(operation)
    try:
        yield
    finally:
        correlation_id_var.reset(token)


# --- validation -----------------------------------------------------------------------------


def _editable(master_type: MasterType) -> None:
    if master_type not in ADMIN_EDITABLE:
        raise _not_editable(master_type)


def _validated(master_type: MasterType, payload: dict[str, Any]) -> Any:
    """The payload as the type's model, or 422 with an error at `payload.<field>`."""
    try:
        return PAYLOAD_MODELS[master_type].model_validate(payload)
    except ValidationError as exc:
        raise _invalid(
            [
                FieldError(
                    path=".".join(["payload", *(str(p) for p in e["loc"])]), message=e["msg"]
                )
                for e in exc.errors()
            ]
        ) from None


def _identity(
    master_type: MasterType, payload: dict[str, Any], row_label: str | None = None
) -> tuple[dict[str, Any], MasterIdentity, bool]:
    """Validate the payload with the type's model; derive the SBAM metadata from its id column.

    Returns (payload, identity, has_status): `has_status` is False for the masters without a
    Status column, whose entry keeps the status it has.
    """
    model = _validated(master_type, payload)
    key = ID_KEY[master_type]
    label = str(getattr(model, key)).strip()
    if not label or not ID_LABEL.fullmatch(label):
        message = f"{ID_HEADER[master_type]} is required: one line of at most 64 characters"
        raise _invalid([FieldError(path=f"payload.{key}", message=message)])
    if row_label is not None and row_label.strip() != label:
        message = f"row_label must equal the {ID_HEADER[master_type]} ({label})"
        raise _invalid([FieldError(path="row_label", message=message)])
    identity = row_identity(master_type, label, model)
    return model.model_dump(mode="json", by_alias=True), identity, status_of(model) is not None


# Fields an admin must fill when creating an entry or saving a new version (#1467, DIG-31 and
# DIG-9): blank or whitespace-only is refused. Approve and reject (rules_service) and the workbook
# import do not pass through here, so a rule saved empty before this check can still be retired.
REQUIRED: dict[MasterType, tuple[tuple[str, str], ...]] = {
    MasterType.RULES: (("rule_type_description", "Rule / Type / Description"),),
}


def _required(master_type: MasterType, payload: dict[str, Any]) -> None:
    missing = [
        FieldError(path=f"payload.{key}", message=f"{header} is required")
        for key, header in REQUIRED.get(master_type, ())
        if not str(payload.get(key) or "").strip()
    ]
    if missing:
        raise _invalid(missing)


def _active_project(session: Session, user: CurrentUser, project_id: uuid.UUID) -> Project:
    """A project of the caller's tenant (else 404) that isn't archived (else 409)."""
    project: Project | None = ProjectRepository(session, user.context()).get(project_id)
    if project is None:
        raise not_found()
    if project.status == ProjectStatus.ARCHIVED:
        raise ApiError(409, ErrorCode.PROJECT_ARCHIVED, "This project is archived and read-only")
    return project


# --- server-assigned ids (#782) -------------------------------------------------------------


def next_id(
    repo: MasterEntryRepository,
    master_type: MasterType,
    payload: MasterPayloadV03,
    counters: dict[str, int],
    taken: Iterable[str] = (),
) -> str:
    """The next `<prefix><nn>` for a blank id column (RULE-CUSTOM-<nnn>).

    The first id of a prefix in a transaction takes a Postgres advisory lock on (tenant, type,
    prefix) until commit, so two writers never compute the same number; the partial unique indexes
    stay the backstop (IntegrityError -> 409). `counters` holds the numbers already handed out in
    this transaction, `taken` the explicit ids of the same request.
    """
    prefix = id_prefix(master_type, payload)
    if prefix not in counters:
        repo.lock_ids(master_type.value, prefix)
        suffixes = (t[len(prefix) :] for t in taken if t.startswith(prefix))
        mine = [int(n) for n in suffixes if n.isdigit()]
        counters[prefix] = max([repo.max_id_number(master_type.value, prefix), *mine])
    counters[prefix] += 1
    width = 3 if prefix == "RULE-CUSTOM-" else 2
    return f"{prefix}{counters[prefix]:0{width}d}"


def with_id(master_type: MasterType, payload: dict[str, Any], new_id: str) -> dict[str, Any]:
    return {**payload, ID_KEY[master_type]: new_id}


# --- entries and versions -------------------------------------------------------------------


def create_entry(
    session: Session, user: CurrentUser, master_type: MasterType, body: MasterEntryCreate
) -> tuple[MasterEntry, MasterEntryVersion]:
    out = apply_create_entry(session, user, master_type, body)
    session.commit()
    return out


def apply_create_entry(
    session: Session,
    user: CurrentUser,
    master_type: MasterType,
    body: MasterEntryCreate,
    in_command: bool = False,
) -> tuple[MasterEntry, MasterEntryVersion]:
    """The entry, its first version and the audit row, NO commit. `in_command`: the project is
    locked FOR SHARE (an archive waits) and the stable-id race is a savepoint 409."""
    _editable(master_type)
    repo = _repo(session, user)
    if body.project_id is not None:
        if in_command:
            project = ProjectRepository(session, user.context()).get_shared(body.project_id)
            if project is None:
                raise not_found()
            if project.status == ProjectStatus.ARCHIVED:
                raise ApiError(
                    409, ErrorCode.PROJECT_ARCHIVED, "This project is archived and read-only"
                )
        else:
            _active_project(session, user, body.project_id)
    payload = body.payload
    _required(master_type, payload)
    if not str(payload.get(ID_KEY[master_type], "")).strip():  # a blank id: the server assigns it
        model = _validated(master_type, payload)
        payload = with_id(master_type, payload, next_id(repo, master_type, model, {}))
    payload, identity, _ = _identity(master_type, payload, body.row_label)
    label = payload[ID_KEY[master_type]].strip()
    entry = MasterEntry(
        project_id=body.project_id,
        master_type=master_type.value,
        stable_id=identity.stable_id,
        row_label=label,
        status=identity.status.value,
        source_kind=identity.source_kind.value,
        current_version=1,
        created_by=user.keycloak_sub,
    )

    def exists() -> ApiError:  # the stable id already exists in this scope
        return ApiError(
            409,
            ErrorCode.CONFLICT,
            "This master already has an entry with this id",
            f"{identity.stable_id} exists; add a version to it instead.",
        )

    with conflict_scope(session, in_command, exists, (IntegrityError,)):
        repo.add(entry)
        version = repo.add_version(
            MasterEntryVersion(
                entry_id=entry.id, version=1, payload=payload, created_by=user.keycloak_sub
            )
        )
        _audit(session, user, "MASTER_ENTRY_CREATED", entry, version)
    return entry, version


def new_version(
    session: Session,
    user: CurrentUser,
    master_type: MasterType,
    entry_id: uuid.UUID,
    body: MasterVersionCreate,
    if_match: str | None,
) -> tuple[MasterEntry, MasterEntryVersion]:
    out = apply_new_version(session, user, master_type, entry_id, body, if_match)
    session.commit()
    return out


def apply_new_version(
    session: Session,
    user: CurrentUser,
    master_type: MasterType,
    entry_id: uuid.UUID,
    body: MasterVersionCreate,
    if_match: str | None,
    in_command: bool = False,
) -> tuple[MasterEntry, MasterEntryVersion]:
    """The new version and its audit row, NO commit."""
    _editable(master_type)
    repo = _repo(session, user)
    entry = repo.get_for_update(entry_id)
    if entry is None or entry.master_type != master_type.value:
        raise not_found()
    if not if_match:
        raise ApiError(
            428, ErrorCode.PRECONDITION_REQUIRED, "If-Match header required on this write"
        )
    if if_match.strip().removeprefix("W/") != etag(entry.row_version):
        raise version_conflict()  # someone saved a version since this one was loaded
    _required(master_type, body.payload)
    payload, identity, has_status = _identity(master_type, body.payload)
    if identity.stable_id != entry.stable_id:
        raise _invalid(
            [
                FieldError(
                    path="payload",
                    message=f"the stable id stays {entry.stable_id}; a new id is a new entry",
                )
            ]
        )
    number = entry.current_version + 1
    with conflict_scope(session, in_command, version_conflict):  # lost the race on (entry, n+1)
        version = repo.add_version(
            MasterEntryVersion(
                entry_id=entry.id, version=number, payload=payload, created_by=user.keycloak_sub
            )
        )
        entry.current_version = number
        if has_status:
            entry.status = identity.status.value
        repo.update(entry, entry.row_version)  # a concurrent writer since load -> stale
        _audit(session, user, "MASTER_VERSION_CREATED", entry, version)
    return entry, version


def retire_entry(
    session: Session,
    user: CurrentUser,
    master_type: MasterType,
    entry_id: uuid.UUID,
    if_match: str | None,
) -> tuple[MasterEntry, MasterEntryVersion]:
    """Retire is the only delete (#782): status RETIRED, every version kept. Idempotent."""
    out = apply_retire_entry(session, user, master_type, entry_id, if_match)
    session.commit()
    return out


def apply_retire_entry(
    session: Session,
    user: CurrentUser,
    master_type: MasterType,
    entry_id: uuid.UUID,
    if_match: str | None,
    in_command: bool = False,
) -> tuple[MasterEntry, MasterEntryVersion]:
    """The retirement and its audit row, NO commit (an already retired entry writes nothing)."""
    _editable(master_type)
    repo = _repo(session, user)
    entry = repo.get_for_update(entry_id)
    if entry is None or entry.master_type != master_type.value:
        raise not_found()
    if not if_match:
        raise ApiError(
            428, ErrorCode.PRECONDITION_REQUIRED, "If-Match header required on this write"
        )
    if if_match.strip().removeprefix("W/") != etag(entry.row_version):
        raise version_conflict()
    version = repo.version(entry)
    if version is None:
        raise not_found()
    if entry.status == MasterStatus.RETIRED.value:
        return entry, version
    entry.status = MasterStatus.RETIRED.value
    with conflict_scope(session, in_command, version_conflict, (StaleRowVersion,)):
        repo.update(entry, entry.row_version)
        _audit(session, user, "MASTER_ENTRY_RETIRED", entry, version)
    return entry, version


def list_entries(
    session: Session,
    user: CurrentUser,
    master_type: MasterType,
    project_id: uuid.UUID | None,
    include_retired: bool = False,
) -> list[tuple[MasterEntry, MasterEntryVersion]]:
    repo = _repo(session, user)
    if project_id is not None:
        _active_project(session, user, project_id)
    entries = repo.of_type(master_type.value, project_id)
    if not include_retired:
        entries = [e for e in entries if e.status != MasterStatus.RETIRED.value]
    versions = repo.current_versions(entries)
    return [(e, versions[e.id]) for e in entries if e.id in versions]


def get_entry(
    session: Session, user: CurrentUser, master_type: MasterType, entry_id: uuid.UUID
) -> tuple[MasterEntry, MasterEntryVersion]:
    repo = _repo(session, user)
    entry = repo.get(entry_id)
    if entry is None or entry.master_type != master_type.value:
        raise not_found()
    version = repo.version(entry)
    if version is None:
        raise not_found()
    return entry, version


# --- snapshots ------------------------------------------------------------------------------


def _resolve(repo: MasterEntryRepository, project_id: uuid.UUID) -> list[SnapshotEntry]:
    entries = repo.for_project(project_id)
    versions = repo.current_versions(entries)
    return resolve(
        project_id,
        (
            Candidate(
                entry_id=e.id,
                project_id=e.project_id,
                master_type=e.master_type,
                stable_id=e.stable_id,
                status=e.status,
                version=e.current_version,
                payload=versions[e.id].payload,
            )
            for e in entries
            if e.id in versions
        ),
    )


def create_snapshot(session: Session, user: CurrentUser, project_id: uuid.UUID) -> MasterSnapshot:
    """Pin the project's current master versions and its parsed master documents (callers: SOW
    generation, knowledge builds)."""
    _active_project(session, user, project_id)
    repo = _repo(session, user)
    pinned = _resolve(repo, project_id)
    documents = pinned_documents(session, user.context().tenant_id, project_id)
    snapshot = repo.add_snapshot(
        MasterSnapshot(
            project_id=project_id,
            entries=[e.model_dump(mode="json") for e in pinned],
            documents=[d.model_dump(mode="json") for d in documents],
            sha256=snapshot_hash(project_id, pinned, documents),
            created_by=user.keycloak_sub,
        )
    )
    session.commit()
    return snapshot


def get_snapshot(session: Session, user: CurrentUser, snapshot_id: uuid.UUID) -> MasterSnapshot:
    snapshot = _repo(session, user).snapshot(snapshot_id)
    if snapshot is None:
        raise not_found()
    return snapshot


def snapshot_documents(
    session: Session, user: CurrentUser, snapshot_id: uuid.UUID
) -> list[SnapshotDocument]:
    """The parsed master documents `snapshot_id` pinned (the caller's tenant's, else 404)."""
    snapshot = _repo(session, user).snapshot(snapshot_id)
    if snapshot is None:
        raise not_found()
    return [SnapshotDocument.model_validate(d) for d in snapshot.documents or []]


def context_outdated(session: Session, user: CurrentUser, snapshot_id: uuid.UUID) -> bool:
    """True when the masters changed since `snapshot_id` was pinned (T07). Starts nothing."""
    repo = _repo(session, user)
    snapshot = repo.snapshot(snapshot_id)
    if snapshot is None:
        raise not_found()
    now = _resolve(repo, snapshot.project_id)
    now_documents = pinned_documents(session, user.context().tenant_id, snapshot.project_id)
    return snapshot_hash(snapshot.project_id, now, now_documents) != snapshot.sha256


# --- master context for Cognee (E3.6) -------------------------------------------------------


def snapshot_mismatch() -> ApiError:
    return ApiError(
        409,
        ErrorCode.SNAPSHOT_PROJECT_MISMATCH,
        "This snapshot belongs to another project",
        "Use a snapshot of the project whose knowledge is being built.",
    )


def export_master_context(
    session: Session,
    user: CurrentUser,
    snapshot_id: uuid.UUID,
    project_id: uuid.UUID,
    storage: StorageBackend,
    now: datetime,
) -> InclusionReport:
    """Write masters.jsonl for `project_id` from `snapshot_id` and report what went in (E3.6).

    The snapshot must be the caller's tenant's (else 404) and this project's (else 409
    SNAPSHOT_PROJECT_MISMATCH), and its sha256 must still recompute. Restricted entries go in only
    when the project allows it. Nothing is fetched: Links / Path stays text.
    """
    repo = _repo(session, user)
    snapshot = repo.snapshot(snapshot_id)
    if snapshot is None:
        raise not_found()
    if snapshot.project_id != project_id:
        raise snapshot_mismatch()
    project: Project | None = ProjectRepository(session, user.context()).get(project_id)
    if project is None:
        raise not_found()
    entries = [SnapshotEntry.model_validate(e) for e in snapshot.entries]
    pinned_documents = [SnapshotDocument.model_validate(d) for d in snapshot.documents or []]
    if snapshot_hash(project_id, entries, pinned_documents) != snapshot.sha256:
        raise ApiError(
            409, ErrorCode.CONFLICT, "Snapshot failed its integrity check", "Take a new snapshot."
        )
    rows = repo.versions_at([(e.entry_id, e.version) for e in entries])
    if len(rows) != len(entries):
        raise ApiError(409, ErrorCode.CONFLICT, "A pinned master version is missing")
    ctx = build_master_context(
        entries,
        {k: Version(payload=v.payload, created_at=v.created_at) for k, v in rows.items()},
        allow_restricted=project.allow_restricted,
        now=now,
    )
    stored = storage.put(
        ctx.jsonl, StorageScope(snapshot.tenant_id, project_id), Kind.OKF, "application/x-ndjson"
    )
    return InclusionReport(
        snapshot_id=snapshot.id,
        dataset=str(project_id),
        storage_key=stored.storage_key,
        sha256=stored.sha256,
        included=[n.node_id for n in ctx.nodes],
        excluded=ctx.excluded,
        refresh_due=ctx.refresh_due,
        warnings=ctx.warnings,
    )


# --- audit ----------------------------------------------------------------------------------


def _audit(
    session: Session,
    user: CurrentUser,
    action: str,
    entry: MasterEntry,
    version: MasterEntryVersion,
) -> None:
    record(
        session,
        tenant_id=entry.tenant_id,
        actor_id=str(user.user_id),
        action=action,
        entity_type="master_entry",
        entity_id=str(entry.id),
        after={
            "master_type": entry.master_type,
            "stable_id": entry.stable_id,
            "status": entry.status,
            "project_id": str(entry.project_id) if entry.project_id else None,
            "version": version.version,
            "version_id": str(version.id),
        },
        correlation_id=_correlation(),
    )
