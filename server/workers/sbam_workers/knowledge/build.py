"""`build_knowledge` (E5.2, TD §13.2-13.3): one knowledge version of a project in Cognee.

`build_version` is the whole step and takes its dependencies as arguments, so tests run it with
a fake Cognee and a temp-dir storage; the activity only builds the real ones. For run `inp`:

  1. allocate the run's knowledge version (BUILDING), or find it on a retry; a version that
     already finished is returned as it is;
  2. pin the masters snapshot (once) and export `masters.jsonl` (E3.6);
  3. take the project's document versions that are PARSED with a CLEAN scan and have a `doc.md`
     derivative; the rest are FAILED in the coverage with a reason;
  4. add each document on its own: one that Cognee refuses is FAILED, the others go on. Cognee
     or Bifrost down (`CogneeUnavailable`) fails the attempt, which Temporal retries. The
     project's goal (#720), when an FDE set one, is added as `goal.md`: context like the masters,
     never a document of the coverage, and a refusal does not fail the build;
  5. prune the project's dataset to this build's scope (#450): every item that is not one of
     these documents, this snapshot, its master documents or the current goal is removed (a
     changed goal, a deleted or replaced
     document, an older snapshot), with the graph nodes only it sourced. Only once something
     was added: a build that fails before that never strips the graph the READY version uses;
  6. cognify (heartbeating from a separate task: it runs for minutes), then count the entities;
  7. save the coverage; the version stays BUILDING. `build_okf_bundle` (E5.3) makes it READY once
     its bundle validates. A retry after this point returns at once (no second cognify).
A provider with no credit left, or the knowledge token cap reached, ends the cognify at once
(#777): FAILED with `ModelCreditExhausted` / `KnowledgeTokenCap`, non-retryable.
No document added, or no entity after cognify: FAILED, non-retryable `EmptyCorpus`. Cognee still
down on the last attempt: FAILED. A FAILED build leaves the previous READY version usable.
Payloads carry ids only; content is read from storage here. Logs carry ids and counts only.
"""

import asyncio
import contextlib
import logging
import os
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Any

import sbam_api.knowledge.models  # noqa: F401 - registers KnowledgeVersion for the state machine
from sbam_api.connections.crypto import KeyRing
from sbam_api.connections.keys import keyring_from_settings
from sbam_api.core.auth import CurrentUser
from sbam_api.core.logging import correlation_id_var
from sbam_api.core.settings import Settings
from sbam_api.db.base import utcnow
from sbam_api.db.repository import TenantContext
from sbam_api.ingest.models import DocumentVersion
from sbam_api.ingest.repository import DocumentVersionRepository
from sbam_api.knowledge.models import KnowledgeVersion
from sbam_api.knowledge.repository import KnowledgeVersionRepository
from sbam_api.knowledge.service import (
    KnowledgeBuilding,
    allocate_version,
    finish_version,
    record_source,
)
from sbam_api.masters.service import create_snapshot, export_master_context, snapshot_documents
from sbam_api.projects.models import Project
from sbam_api.projects.repository import ProjectRepository
from sbam_api.state_machine.service import SYSTEM_ACTOR_ID
from sbam_api.storage.base import Kind, StorageBackend, StorageScope
from sbam_api.storage.factory import make_backend
from sbam_contracts.documents import ScanStatus
from sbam_contracts.knowledge import (
    CoverageEntry,
    ItemSource,
    KnowledgeCoverage,
    KnowledgeItem,
    ProjectScope,
    SourceStatus,
)
from sbam_contracts.pipeline import IdResult
from sbam_contracts.runs import RunInput, TaskQueue
from sbam_contracts.state_machines import Actor, KnowledgeVersionState
from sbam_contracts.state_machines import DocumentVersionState as D
from sqlalchemy.orm import Session, sessionmaker
from temporalio import activity
from temporalio.exceptions import ApplicationError

from sbam_workers import mirror
from sbam_workers.fenced import assert_run_live, fenced_rerun
from sbam_workers.knowledge.cognee_adapter import CogneeAdapter, CogneeUnavailable, item_key
from sbam_workers.knowledge.derivatives import DOC_MD, Derivative, derivatives_of
from sbam_workers.knowledge.embedding_probe import EmbeddingProviderRejected, probe_embeddings
from sbam_workers.knowledge.masking import Masker, Vault, flagged_from_masters
from sbam_workers.llm.meter import CogneeStopped, Stop, StopCause
from sbam_workers.registry import activity_for
from sbam_workers.settings import WorkerSettings

log = logging.getLogger("sbam_workers.knowledge.build")

BUILD_KNOWLEDGE_ATTEMPTS = 5  # TD §13.3; ProjectPipeline's PLAN uses the same (a test checks)
HEARTBEAT_SECONDS = 30.0  # the activity's heartbeat timeout is 2 minutes
CANCELLED_DETAIL = "cancelled by the FDE"
EMPTY_CORPUS = "EmptyCorpus"
COGNEE_UNAVAILABLE = "CogneeUnavailable"
EMBEDDING_PROVIDER_REJECTED = "EmbeddingProviderRejected"
BUILDING_ELSEWHERE = "KnowledgeBuilding"
NOT_PARSED = "NOT_PARSED"  # not PARSED + CLEAN, or no doc.md derivative (E4.5)
SYSTEM_SUB = "system:knowledge"  # `created_by` of the snapshot this build pins


class EmptyCorpus(Exception):  # noqa: N818 - name from the E5.2 spec
    """Nothing usable reached the graph; retrying cannot help."""


@dataclass(frozen=True)
class BuildDeps:
    sessions: sessionmaker[Session]
    storage: StorageBackend
    adapter: CogneeAdapter
    keyring: KeyRing  # masking Vault (ADR 0030 companion): values encrypted, never in BuildDeps
    heartbeat: Callable[[], None] = lambda: None
    probe: Callable[[], Awaitable[None]] | None = None  # fails fast on a refused provider key
    derivatives: Callable[[Any], dict[str, Derivative]] = derivatives_of
    clock: Callable[[], datetime] = utcnow
    heartbeat_seconds: float = HEARTBEAT_SECONDS


@dataclass(frozen=True)
class _Version:
    id: uuid.UUID
    number: int
    state: str
    snapshot_id: uuid.UUID | None
    graph_built: bool  # coverage has entities: steps 1-6 are done


def _system_user(inp: RunInput) -> CurrentUser:
    """The masters service's caller for a knowledge build: the run's tenant, no roles."""
    return CurrentUser(
        user_id=uuid.UUID(int=0),
        keycloak_sub=SYSTEM_SUB,
        tenant_id=inp.tenant_id,
        roles=frozenset(),
    )


def _ctx(inp: RunInput) -> TenantContext:
    return TenantContext(inp.tenant_id, inp.project_id)


async def _live(deps: BuildDeps, inp: RunInput) -> None:
    """Refuse (non-retryable `RunRefused`) unless the run's authority is live NOW.

    Awaited right before every Cognee call that writes: a Cognee write cannot be rolled back, so a
    revoked or expired run must be stopped before it, not detected after the commit."""
    await asyncio.to_thread(assert_run_live, deps.sessions, inp.tenant_id, inp.run_id)


def _allocate(deps: BuildDeps, inp: RunInput) -> _Version:
    """The run's version. A rebuild's was allocated by the API (event `rebuild`); the pipeline's
    is allocated here."""

    def business(session: Session) -> _Version:
        version = allocate_version(
            session,
            _ctx(inp),
            run_id=inp.run_id,
            event="build_started",
            actor=Actor.SYSTEM,
            actor_id=SYSTEM_ACTOR_ID,
            correlation_id=inp.correlation_id,
        )
        session.commit()
        built = KnowledgeCoverage.model_validate(version.coverage or {}).entities > 0
        return _Version(
            version.id, version.version, version.state, version.master_snapshot_id, built
        )

    return fenced_rerun(
        deps.sessions,
        inp.tenant_id,
        inp.run_id,
        "kv_allocate:" + str(inp.run_id),
        [str(inp.run_id)],
        business,
    )


def extraction_fingerprint(env: Mapping[str, str]) -> str:
    """What decides the graph's content. Cognee skips documents it already processed, so a rebuild
    after a change here (mock -> real LLM, another embedder) would silently keep the old graph."""
    names = ("LLM_PROVIDER", "LLM_MODEL", "EMBEDDING_MODEL", "EMBEDDING_DIMENSIONS")
    return "|".join(env.get(name, "") for name in names)


def _graph_is_stale(deps: BuildDeps, inp: RunInput, version_id: uuid.UUID, current: str) -> bool:
    """True when the project's graph came from other models (or from before this was recorded) and
    this version has not reset it yet. Read only: `_stamp_extraction` records the reset afterwards,
    so a reset that failed (Cognee down) is tried again by the retry instead of being forgotten."""
    with deps.sessions() as session:
        repo = KnowledgeVersionRepository(session, _ctx(inp))
        row = repo.get(version_id)
        if row is None:
            raise RuntimeError("knowledge version vanished")
        if (row.coverage or {}).get("extraction") == current:
            return False  # an earlier attempt of this version already reset it (or none was needed)
        previous = repo.latest_before(row.version)
        return previous is not None and (previous.coverage or {}).get("extraction") != current


def _stamp_extraction(deps: BuildDeps, inp: RunInput, version_id: uuid.UUID, current: str) -> None:
    def business(session: Session) -> None:
        row = KnowledgeVersionRepository(session, _ctx(inp)).get(version_id)
        if row is None:
            raise RuntimeError("knowledge version vanished")
        row.coverage = {**dict(row.coverage or {}), "extraction": current}
        session.commit()

    return fenced_rerun(
        deps.sessions,
        inp.tenant_id,
        inp.run_id,
        "kv_stamp:" + f"{version_id}" + current,
        [f"{version_id}" + current],
        business,
    )


def _pin_masters(
    deps: BuildDeps, inp: RunInput, version: _Version
) -> tuple[KnowledgeItem, int, list[KnowledgeItem]]:
    """The version's snapshot (pinned once, kept on retries) as a MASTERS item, the number of
    master entries in it, and a MASTER_DOCUMENT item for each parsed master document it pinned."""
    user = _system_user(inp)

    def apply(session: Session) -> tuple[Any, Any, Any]:
        row = KnowledgeVersionRepository(session, _ctx(inp)).get(version.id)
        if row is None:
            raise RuntimeError("knowledge version vanished")
        snapshot_id = (
            row.master_snapshot_id or version.snapshot_id
        )  # re-read: a retry keeps the pinned snapshot
        if snapshot_id is None:
            snapshot_id = create_snapshot(session, user, inp.project_id).id
            row.master_snapshot_id = snapshot_id
            session.commit()
        report = export_master_context(
            session, user, snapshot_id, inp.project_id, deps.storage, deps.clock()
        )
        pinned = snapshot_documents(session, user, snapshot_id)
        return report, pinned, snapshot_id

    report, pinned, snapshot_id = fenced_rerun(
        deps.sessions, inp.tenant_id, inp.run_id, "kv_pin_masters", [str(version.id)], apply
    )
    item = KnowledgeItem(
        source=ItemSource.MASTERS,
        source_id=snapshot_id,
        sha256=report.sha256,
        storage_key=report.storage_key,
    )
    documents = [
        KnowledgeItem(
            source=ItemSource.MASTER_DOCUMENT,
            source_id=doc.document_id,
            sha256=doc.derived_md_key.rsplit("/", 1)[-1],  # derivatives are named by their hash
            storage_key=doc.derived_md_key,
        )
        for doc in pinned
    ]
    return item, len(report.included), documents


def _masker(deps: BuildDeps, inp: RunInput, masters: KnowledgeItem) -> Masker:
    """One project Vault for this build (ADR 0030 companion): the admin's flag, read from the
    pinned masters.jsonl, plus the Vault itself. Built once per build so every item masked in this
    run agrees on the same tokens as the SOW/ISATVON bundle-load path (`sow.generate._bundle`),
    which reads the same masters export straight from storage."""
    text = deps.storage.get(masters.storage_key).decode("utf-8")
    vault = Vault(deps.sessions, _ctx(inp), deps.keyring)
    return Masker(vault, flagged_from_masters(text))


def goal_markdown(goal: str) -> bytes:
    """`goal.md`: the FDE's goal as one small Markdown file Cognee reads like any other."""
    return f"# Project goal\n\n{goal.strip()}\n".encode()


def _goal(deps: BuildDeps, inp: RunInput) -> KnowledgeItem | None:
    """The project's goal (#720) as a PROJECT_GOAL item, None when no goal is set. Stored once per
    content (the key names its hash), so a rebuild with the same goal adds nothing new."""
    with deps.sessions() as session:
        project: Project | None = ProjectRepository(session, _ctx(inp)).get(inp.project_id)
        goal = project.goal if project is not None else None
    if not goal:
        return None
    stored = deps.storage.put(
        goal_markdown(goal), StorageScope(inp.tenant_id, inp.project_id), Kind.OKF, "text/markdown"
    )
    return KnowledgeItem(
        source=ItemSource.PROJECT_GOAL,
        source_id=inp.project_id,
        sha256=stored.sha256,
        storage_key=stored.storage_key,
    )


def _documents(deps: BuildDeps, inp: RunInput) -> tuple[list[KnowledgeItem], list[CoverageEntry]]:
    """Items for the usable document versions; FAILED entries for the others."""
    items: list[KnowledgeItem] = []
    failed: list[CoverageEntry] = []
    with deps.sessions() as session:
        repo = DocumentVersionRepository(session, _ctx(inp))
        for version_id in repo.active_ids():
            version: DocumentVersion | None = repo.get(version_id)
            if version is None:
                continue
            md = deps.derivatives(version).get(DOC_MD)
            usable = version.state == D.PARSED.value and version.scan_status == ScanStatus.CLEAN
            if not usable or md is None:
                failed.append(
                    CoverageEntry(
                        document_version_id=version.id,
                        status=SourceStatus.FAILED,
                        reason=NOT_PARSED,
                    )
                )
                continue
            items.append(
                KnowledgeItem(
                    source=ItemSource.DOCUMENT,
                    source_id=version.id,
                    sha256=md.sha256,
                    storage_key=md.storage_key,
                )
            )
    return items, failed


def _record(
    deps: BuildDeps,
    inp: RunInput,
    version_id: uuid.UUID,
    entries: list[CoverageEntry],
    sha: dict[uuid.UUID, str],
) -> None:
    def business(session: Session) -> None:
        row = KnowledgeVersionRepository(session, _ctx(inp)).get(version_id)
        if row is None:
            raise RuntimeError("knowledge version vanished")
        for entry in entries:
            record_source(session, _ctx(inp), row, entry, sha.get(entry.document_version_id))
        session.commit()

    return fenced_rerun(
        deps.sessions,
        inp.tenant_id,
        inp.run_id,
        "kv_sources:" + f"{version_id}",
        [f"{version_id}"],
        business,
    )


def _finish(
    deps: BuildDeps,
    inp: RunInput,
    version_id: uuid.UUID,
    coverage: KnowledgeCoverage,
    error: str | None,
) -> None:
    def business(session: Session) -> None:
        row: KnowledgeVersion | None = KnowledgeVersionRepository(session, _ctx(inp)).get(
            version_id
        )
        if row is None:
            raise RuntimeError("knowledge version vanished")
        finish_version(
            session,
            _ctx(inp),
            row,
            ready=error is None,
            coverage=coverage,
            correlation_id=inp.correlation_id,
            error_reason=error,
        )
        session.commit()

    return fenced_rerun(
        deps.sessions,
        inp.tenant_id,
        inp.run_id,
        "kv_finish:" + f"{version_id}",
        [f"{version_id}"],
        business,
    )


def _save_coverage(
    deps: BuildDeps, inp: RunInput, version_id: uuid.UUID, coverage: KnowledgeCoverage
) -> None:
    def business(session: Session) -> None:
        row = KnowledgeVersionRepository(session, _ctx(inp)).get(version_id)
        if row is None:
            raise RuntimeError("knowledge version vanished")
        row.coverage = coverage.model_dump(mode="json")
        session.commit()

    return fenced_rerun(
        deps.sessions,
        inp.tenant_id,
        inp.run_id,
        "kv_coverage:" + f"{version_id}:{coverage.model_dump_json()[:80]}",
        [f"{version_id}:{coverage.model_dump_json()[:80]}"],
        business,
    )


def cancel_requested(sessions: sessionmaker[Session], ctx: TenantContext, kv_id: uuid.UUID) -> bool:
    """The FDE asked to stop this build (#1199: `POST P/knowledge/{kv_id}/cancel`)."""
    with sessions() as session:
        row = KnowledgeVersionRepository(session, ctx).get(kv_id)
        return row is not None and row.cancel_requested_at is not None


async def _stop_if_cancelled(deps: BuildDeps, inp: RunInput, kv_id: uuid.UUID) -> None:
    """Between the steps before cognify (they have no heartbeat task): end the build now."""
    if await asyncio.to_thread(cancel_requested, deps.sessions, _ctx(inp), kv_id):
        raise CogneeStopped(StopCause.CANCELLED, CANCELLED_DETAIL)


async def _heartbeating[R](
    deps: BuildDeps, work: Awaitable[R], inp: RunInput, kv_id: uuid.UUID
) -> R:
    """Run `work` while a separate task heartbeats, so a minutes-long cognify stays alive. After
    each beat it reads the version's cancel request (#1199): one makes `stop.run` cancel `work`
    and raise `CogneeStopped(CANCELLED)`, the way #777 ends a build (the same `Stop` object)."""
    stop = Stop()

    async def beat() -> None:
        while True:
            deps.heartbeat()
            try:
                if await asyncio.to_thread(cancel_requested, deps.sessions, _ctx(inp), kv_id):
                    stop.trigger(StopCause.CANCELLED, CANCELLED_DETAIL)
                    return
            except Exception:  # a failed read must never stop the heartbeats
                log.exception("could not read the knowledge build's cancel request")
            await asyncio.sleep(deps.heartbeat_seconds)

    beater = asyncio.create_task(beat())
    try:
        return await stop.run(work)
    finally:
        beater.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await beater


async def build_version(deps: BuildDeps, inp: RunInput, *, attempt: int = 1) -> uuid.UUID:
    """The knowledge version id of run `inp`. See the module docstring for the steps."""
    correlation_id_var.set(inp.correlation_id)  # adapter log lines carry it (#351)
    try:
        version = await asyncio.to_thread(_allocate, deps, inp)
    except KnowledgeBuilding:  # another build of this project is running; try again later
        raise ApplicationError(
            "another knowledge build is running", type=BUILDING_ELSEWHERE
        ) from None
    if version.state != KnowledgeVersionState.BUILDING.value or version.graph_built:
        return version.id  # a retry after the version finished
    scope = ProjectScope(tenant_id=inp.tenant_id, project_id=inp.project_id)
    extraction = extraction_fingerprint(os.environ)
    coverage = KnowledgeCoverage(extraction=extraction)
    try:
        masters, included, master_docs = await asyncio.to_thread(_pin_masters, deps, inp, version)
        items, entries = await asyncio.to_thread(_documents, deps, inp)
        goal = await asyncio.to_thread(_goal, deps, inp)
        masker = await asyncio.to_thread(_masker, deps, inp, masters)
        sha = {item.source_id: item.sha256 for item in items}
        if deps.probe is not None:
            await deps.probe()
        await _live(deps, inp)
        await deps.adapter.ensure_dataset(scope)
        if await asyncio.to_thread(_graph_is_stale, deps, inp, version.id, extraction):
            log.info("graph built by other models: starting it afresh")
            await _live(deps, inp)
            await deps.adapter.delete_dataset(scope)
            await deps.adapter.ensure_dataset(scope)  # the dataset may go with its data
        await asyncio.to_thread(_stamp_extraction, deps, inp, version.id, extraction)
        for item in items:
            await _stop_if_cancelled(deps, inp, version.id)
            await _live(deps, inp)
            entries.append(await _add_one(deps.adapter, scope, item, masker))
        if included:
            await _live(deps, inp)
        if included and not await _add_masters(deps.adapter, scope, masters, masker):
            included = 0
        added_docs = 0
        for master_doc in master_docs:  # context only: never an FDE source (C3)
            await _live(deps, inp)
            added_docs += await _add_masters(deps.adapter, scope, master_doc, masker)
        if goal is not None:
            await _live(deps, inp)
        if goal is not None and not await _add_masters(deps.adapter, scope, goal, masker):
            goal = None  # context only, like the masters: a refusal never fails the build
        context = (masters, *master_docs, *([goal] if goal else []))
        coverage = KnowledgeCoverage(
            documents=_sorted(entries),
            masters_included=included,
            master_documents=added_docs,
            extraction=extraction,
        )
        await asyncio.to_thread(_record, deps, inp, version.id, coverage.documents, sha)
        if not any(e.status is SourceStatus.ADDED for e in entries):
            raise EmptyCorpus("no document could be added")
        await _stop_if_cancelled(deps, inp, version.id)
        await _live(deps, inp)
        await deps.adapter.prune(scope, {item_key(i) for i in (*items, *context)})
        await _live(deps, inp)
        await _heartbeating(deps, deps.adapter.cognify(scope), inp, version.id)
        page = await deps.adapter.graph_page(scope, None, 1)
        coverage = coverage.model_copy(update={"entities": page.total_nodes})
        if page.total_nodes == 0:
            raise EmptyCorpus("cognify produced no entities")
    except EmptyCorpus as exc:
        await asyncio.to_thread(_finish, deps, inp, version.id, coverage, EMPTY_CORPUS)
        raise ApplicationError(str(exc), type=EMPTY_CORPUS, non_retryable=True) from None
    except EmbeddingProviderRejected as exc:  # a dead key stays dead: do not burn the retries
        await asyncio.to_thread(
            _finish, deps, inp, version.id, coverage, EMBEDDING_PROVIDER_REJECTED
        )
        raise ApplicationError(
            str(exc), type=EMBEDDING_PROVIDER_REJECTED, non_retryable=True
        ) from None
    except CogneeStopped as exc:  # no credit, the token cap (#777), or the FDE's stop (#1199)
        await asyncio.to_thread(_finish, deps, inp, version.id, coverage, exc.cause.value)
        raise ApplicationError(str(exc), type=exc.cause.value, non_retryable=True) from None
    except CogneeUnavailable as exc:
        if attempt >= BUILD_KNOWLEDGE_ATTEMPTS:  # Temporal will not retry: record the failure
            await asyncio.to_thread(_finish, deps, inp, version.id, coverage, COGNEE_UNAVAILABLE)
        raise ApplicationError(str(exc), type=COGNEE_UNAVAILABLE) from None
    await asyncio.to_thread(_save_coverage, deps, inp, version.id, coverage)
    log.info(
        "knowledge graph built",
        extra={
            "tenant_id": str(inp.tenant_id),
            "project_id": str(inp.project_id),
            "version": version.number,
            "entities": coverage.entities,
        },
    )
    return version.id


async def _add_one(
    adapter: CogneeAdapter, scope: ProjectScope, item: KnowledgeItem, masker: Masker
) -> CoverageEntry:
    """One document; Cognee down propagates, anything else is this document's failure only."""
    try:
        await adapter.add(scope, [item], masker)
    except CogneeUnavailable:
        raise
    except Exception as exc:  # one failing document must not stop the others
        return CoverageEntry(
            document_version_id=item.source_id,
            status=SourceStatus.FAILED,
            reason=type(exc).__name__,
        )
    return CoverageEntry(document_version_id=item.source_id, status=SourceStatus.ADDED)


async def _add_masters(
    adapter: CogneeAdapter, scope: ProjectScope, item: KnowledgeItem, masker: Masker
) -> bool:
    """The masters context (masters.jsonl, or a parsed master document) helps but is not
    required: a refusal is logged, the build goes on."""
    try:
        await adapter.add(scope, [item], masker)
    except CogneeUnavailable:
        raise
    except Exception as exc:
        log.warning("masters context not added", extra={"exc_type": type(exc).__name__})
        return False
    return True


def _sorted(entries: list[CoverageEntry]) -> list[CoverageEntry]:
    return sorted(entries, key=lambda e: str(e.document_version_id))


@lru_cache(maxsize=1)
def _deps() -> BuildDeps:
    from sbam_workers.knowledge.cognee_backend import default_adapter

    return BuildDeps(
        sessions=mirror.sessions(),
        storage=make_backend(WorkerSettings()),  # type: ignore[call-arg]  # values from the env
        adapter=default_adapter(),
        keyring=keyring_from_settings(Settings()),  # type: ignore[call-arg]  # values from the env
        probe=probe_embeddings,
    )


def _with_heartbeat(deps: BuildDeps) -> BuildDeps:
    return BuildDeps(
        sessions=deps.sessions,
        storage=deps.storage,
        adapter=deps.adapter,
        keyring=deps.keyring,
        heartbeat=activity.heartbeat,
        probe=deps.probe,
        derivatives=deps.derivatives,
        clock=deps.clock,
        heartbeat_seconds=deps.heartbeat_seconds,
    )


@activity_for(TaskQueue.KNOWLEDGE)
@activity.defn(name="build_knowledge")
async def build_knowledge(inp: RunInput) -> IdResult:
    deps = _with_heartbeat(_deps())
    return IdResult(id=await build_version(deps, inp, attempt=activity.info().attempt))
