"""Queries on `temporal_runs`. Feature code uses `TemporalRunRepository` (tenant-scoped).

`unfinished_runs` is the one cross-tenant query: the reconciler (a system job with no caller) uses
it to find rows still RUNNING. It is never reachable from a request.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sbam_contracts.runs import TERMINAL_STATES, Run, RunState, SubjectType
from sqlalchemy import cast, func, or_, select
from sqlalchemy.orm import Session, aliased

from sbam_api.db.repository import TenantScopedRepository
from sbam_api.temporal.models import TemporalRun

# BuildStage.WAIT_RETRY / WAIT_REPO: a build parked for the FDE (a person, not a fault)
WAITING_STAGES = ("wait_retry", "wait_repo_choice")


class TemporalRunRepository(TenantScopedRepository[TemporalRun]):
    model = TemporalRun

    def find(self, temporal_workflow_id: str, temporal_run_id: str) -> TemporalRun | None:
        query = self._scoped().where(
            TemporalRun.temporal_workflow_id == temporal_workflow_id,
            TemporalRun.temporal_run_id == temporal_run_id,
        )
        return self.session.scalars(query).one_or_none()

    def latest_for_subject(self, subject_type: str, subject_id: uuid.UUID) -> TemporalRun | None:
        """The newest run recorded for a subject (a document version, a project, ...)."""
        query = (
            self._scoped()
            .where(TemporalRun.subject_type == subject_type, TemporalRun.subject_id == subject_id)
            .order_by(TemporalRun.id.desc())
            .limit(1)
        )
        return self.session.scalars(query).one_or_none()

    def latest_for_subjects(
        self, subject_type: str, subject_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, TemporalRun]:
        """`latest_for_subject` for many subjects in one query (the Build & Test grid); a subject
        without a run is absent. Newest is the highest id, as there."""
        if not subject_ids:
            return {}
        newest_first = func.row_number().over(
            partition_by=TemporalRun.subject_id, order_by=TemporalRun.id.desc()
        )
        ranked = (
            self._scoped()
            .where(
                TemporalRun.subject_type == subject_type, TemporalRun.subject_id.in_(subject_ids)
            )
            .add_columns(newest_first.label("newest"))
            .subquery()
        )
        run = aliased(TemporalRun, ranked)
        rows = self.session.scalars(select(run).where(ranked.c.newest == 1))
        return {row.subject_id: row for row in rows}

    def latest_for_workflow_id(self, temporal_workflow_id: str) -> TemporalRun | None:
        """The newest run of a Temporal workflow id (e.g. `pipeline-<project_id>`)."""
        query = (
            self._scoped()
            .where(TemporalRun.temporal_workflow_id == temporal_workflow_id)
            .order_by(TemporalRun.id.desc())
            .limit(1)
        )
        return self.session.scalars(query).one_or_none()

    def apply(
        self,
        temporal_workflow_id: str,
        temporal_run_id: str,
        state: RunState,
        current_stage: str | None,
        last_error: str | None,
    ) -> bool:
        """Record a state/stage change. Idempotent; a terminal row never changes again.

        Returns False only when there is no row yet (the API writes it right after the start, so
        a fast workflow can get here first; the caller retries).
        """
        row = self.find(temporal_workflow_id, temporal_run_id)
        if row is None:
            return False
        if RunState(row.state) in TERMINAL_STATES:
            return True
        if (row.state, row.current_stage, row.last_error) == (state, current_stage, last_error):
            return True
        row.state, row.current_stage, row.last_error = state.value, current_stage, last_error
        self.update(row, row.row_version)
        return True


def unfinished_runs(
    session: Session, started_before: datetime, limit: int = 100
) -> list[TemporalRun]:
    """System job only (reconciler): RUNNING rows of every tenant, oldest first."""
    query = (
        select(TemporalRun)
        .where(
            TemporalRun.state == RunState.RUNNING.value,
            TemporalRun.deleted_at.is_(None),
            TemporalRun.created_at < started_before,
        )
        .order_by(TemporalRun.id)
        .limit(limit)
    )
    return list(session.scalars(query))


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)  # SQLite drops the zone


def to_run(row: TemporalRun) -> Run:
    return Run(
        id=row.id,
        temporal_workflow_id=row.temporal_workflow_id,
        temporal_run_id=row.temporal_run_id,
        type=row.type,
        subject_type=SubjectType(row.subject_type),
        subject_id=row.subject_id,
        state=RunState(row.state),
        current_stage=row.current_stage,
        last_error=row.last_error,
        started_at=_utc(row.created_at),
        updated_at=_utc(row.updated_at),
    )


def longest_idle_build_seconds(session: Session, now: datetime | None = None) -> float:
    """How long the build that has gone longest without a stage change has been quiet, in seconds
    (0 when no Sub-Skill build is running). Cross-tenant on purpose and a single number: the
    `sbam_build_idle_seconds` gauge behind the stuck-stage alert (#926) carries no id and no tenant.
    """
    query = select(func.min(TemporalRun.updated_at)).where(
        TemporalRun.state == RunState.RUNNING.value,
        TemporalRun.subject_type == SubjectType.SUB_SKILL.value,
        TemporalRun.deleted_at.is_(None),
        # waiting for a person is not stuck: the FDE's repository answer or a Retry
        or_(TemporalRun.current_stage.is_(None), TemporalRun.current_stage.not_in(WAITING_STAGES)),
    )
    oldest = session.scalar(query)
    if oldest is None:
        return 0.0
    if oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=UTC)
    return max(0.0, ((now or datetime.now(UTC)) - oldest).total_seconds())


@dataclass(frozen=True)
class OrphanStart:
    """A pipeline start that COMMITTED (state moved, `PIPELINE_STARTED` audit with its run id) but
    has
    no run row."""

    tenant_id: uuid.UUID
    project_id: uuid.UUID
    run_id: uuid.UUID
    actor_id: str
    before: str  # the project state the start left
    attempts: int  # sweep re-drives so far
    answers: int = 0  # clarification answers the start carried (a count: never stored for re-drive)


def orphan_starts(
    session: Session, committed_before: datetime, limit: int = 50
) -> list[OrphanStart]:
    """System job only (reconciler): committed starts of every tenant whose run row is absent and
    whose project is still in the state the start entered. Latest start per project; oldest first.
    """
    from sbam_api.audit.models import AuditLog
    from sbam_api.projects.models import Project

    started = session.scalars(
        select(AuditLog)
        .join(
            Project,
            (Project.id == cast(AuditLog.entity_id, Project.id.type))
            & (Project.tenant_id == AuditLog.tenant_id),
        )
        .where(
            AuditLog.action == "PIPELINE_STARTED",
            AuditLog.entity_type == "project",
            AuditLog.at < committed_before,
            Project.state.in_(("INGESTING", "KNOWLEDGE_BUILDING")),
        )
        .order_by(AuditLog.at.desc())
        .limit(limit * 4)
    ).all()
    latest: dict[str, AuditLog] = {}
    for row in started:
        if row.entity_id is not None:
            latest.setdefault(row.entity_id, row)  # newest first
    out: list[OrphanStart] = []
    for entity_id, row in sorted(latest.items(), key=lambda kv: kv[1].at):
        run_id = uuid.UUID((row.after or {})["run_id"])
        if session.get(TemporalRun, run_id) is not None:
            continue
        attempts = session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.action == "PIPELINE_START_SWEPT",
                AuditLog.entity_id == entity_id,
                AuditLog.tenant_id == row.tenant_id,
                AuditLog.after["run_id"].as_string() == str(run_id),
            )
        )
        out.append(
            OrphanStart(
                row.tenant_id,  # type: ignore[arg-type]
                uuid.UUID(entity_id),
                run_id,
                row.actor_id,
                str((row.before or {}).get("state", "")),
                int(attempts or 0),
            )
        )
        if len(out) >= limit:
            break
    return out


def orphan_rebuilds(
    session: Session, committed_before: datetime, limit: int = 50
) -> list[OrphanStart]:
    """System job only: knowledge rebuilds that COMMITTED (BUILDING version for a run id,
    `KNOWLEDGE_REBUILD_STARTED` audit) but have no run row. Same shape as `orphan_starts`; `before`
    carries no state (the version is the state).
    """
    from sbam_api.audit.models import AuditLog
    from sbam_api.knowledge.models import KnowledgeVersion

    rows = session.scalars(
        select(AuditLog)
        .where(
            AuditLog.action == "KNOWLEDGE_REBUILD_STARTED",
            AuditLog.entity_type == "project",
            AuditLog.at < committed_before,
        )
        .order_by(AuditLog.at.desc())
        .limit(limit * 4)
    ).all()
    out: list[OrphanStart] = []
    seen: set[str] = set()
    for row in rows:
        if row.entity_id in seen or row.entity_id is None:
            continue
        seen.add(row.entity_id)
        run_id = uuid.UUID((row.after or {})["run_id"])
        version = session.scalar(
            select(KnowledgeVersion).where(
                KnowledgeVersion.run_id == run_id, KnowledgeVersion.tenant_id == row.tenant_id
            )
        )
        if (
            version is None
            or version.state != "BUILDING"
            or session.get(TemporalRun, run_id) is not None
        ):
            continue
        attempts = session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.action == "KNOWLEDGE_REBUILD_SWEPT",
                AuditLog.entity_id == row.entity_id,
                AuditLog.tenant_id == row.tenant_id,
                AuditLog.after["run_id"].as_string() == str(run_id),
            )
        )
        out.append(
            OrphanStart(
                row.tenant_id,  # type: ignore[arg-type]
                uuid.UUID(row.entity_id),
                run_id,
                row.actor_id,
                "",
                int(attempts or 0),
            )
        )
        if len(out) >= limit:
            break
    return out


def orphan_regenerates(
    session: Session, committed_before: datetime, limit: int = 50
) -> list[OrphanStart]:
    """System job only: SOW regenerations RESUMED from SOW_GENERATION_FAILED that committed (project
    now SOW_GENERATING, `SOW_REGENERATE_STARTED` audit with resumed=true) but have no run row."""
    from sbam_api.audit.models import AuditLog
    from sbam_api.projects.models import Project

    rows = session.scalars(
        select(AuditLog)
        .join(
            Project,
            (Project.id == cast(AuditLog.entity_id, Project.id.type))
            & (Project.tenant_id == AuditLog.tenant_id),
        )
        .where(
            AuditLog.action == "SOW_REGENERATE_STARTED",
            AuditLog.entity_type == "project",
            AuditLog.at < committed_before,
            Project.state == "SOW_GENERATING",
        )
        .order_by(AuditLog.at.desc())
        .limit(limit * 4)
    ).all()
    out: list[OrphanStart] = []
    seen: set[str] = set()
    for row in rows:
        if row.entity_id is None or row.entity_id in seen:
            continue
        seen.add(row.entity_id)
        after = row.after or {}
        if not after.get("resumed"):
            continue
        run_id = uuid.UUID(after["run_id"])
        if session.get(TemporalRun, run_id) is not None:
            continue
        attempts = session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.action == "SOW_REGENERATE_SWEPT",
                AuditLog.entity_id == row.entity_id,
                AuditLog.tenant_id == row.tenant_id,
                AuditLog.after["run_id"].as_string() == str(run_id),
            )
        )
        out.append(
            OrphanStart(
                row.tenant_id,  # type: ignore[arg-type]
                uuid.UUID(row.entity_id),
                run_id,
                row.actor_id,
                "",
                int(attempts or 0),
                int(after.get("answers", 0)),
            )
        )
        if len(out) >= limit:
            break
    return out


@dataclass(frozen=True)
class OrphanSignal:
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    action: str  # the committed *_REQUESTED audit action
    signal_key: str
    actor_id: str
    chosen: list[uuid.UUID]
    wanted: list[uuid.UUID]
    attempts: int
    prior: dict[str, str]  # sub_skill_id -> the state it left when the command moved it to BUILDING


def orphan_signals(
    session: Session, action: str, committed_before: datetime, window: timedelta, limit: int = 50
) -> list[OrphanSignal]:
    """System job only: committed signal commands (`action` audit carrying `signal_key`) that were
    never settled (no `<action>_SETTLED` audit) inside the recent window. The workflow's own
    outcome query stays the authority.
    """
    from sbam_api.audit.models import AuditLog

    rows = session.scalars(
        select(AuditLog)
        .where(
            AuditLog.action == action,
            AuditLog.at < committed_before,
            AuditLog.at > committed_before - window,
        )
        .order_by(AuditLog.at)
        .limit(limit * 4)
    ).all()
    out: list[OrphanSignal] = []
    for row in rows:
        after = row.after or {}
        key = after.get("signal_key")
        if not key or row.tenant_id is None:
            continue
        settled = session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.action == action + "_SETTLED",
                AuditLog.tenant_id == row.tenant_id,
                AuditLog.after["signal_key"].as_string() == key,
            )
        )
        if settled:
            continue
        attempts = session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.action == action + "_SWEPT",
                AuditLog.tenant_id == row.tenant_id,
                AuditLog.after["signal_key"].as_string() == key,
            )
        )
        out.append(
            OrphanSignal(
                row.tenant_id, uuid.UUID(after["project_id"]), action, key, row.actor_id,
                [uuid.UUID(i) for i in after.get("chosen", [])],
                [uuid.UUID(i) for i in after.get("sub_skill_ids", [])],
                int(attempts or 0),
                dict(after.get("prior", {})),
            )
        )  # fmt: skip
        if len(out) >= limit:
            break
    return out


@dataclass(frozen=True)
class OrphanDecision:
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    workflow_id: uuid.UUID
    sub_skill_id: uuid.UUID
    action: str  # the committed ISATVON_PATCH_* audit action
    key: str  # the request's Idempotency-Key (decision AND retry signal)
    actor_id: str
    reason: str | None
    attempts: int


DECISION_ACTIONS = ("ISATVON_PATCH_ACCEPTED", "ISATVON_PATCH_REJECTED")


def orphan_decisions(
    session: Session, committed_before: datetime, window: timedelta, limit: int = 50
) -> list[OrphanDecision]:
    """System job only: committed held-patch decisions whose `retry` signal was never settled or
    abandoned."""
    from sbam_api.audit.models import AuditLog

    def count(row: AuditLog, action: str) -> int:
        return int(
            session.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(
                    AuditLog.action == action,
                    AuditLog.tenant_id == row.tenant_id,
                    AuditLog.after["key"].as_string() == row.idempotency_key,
                )
            )
            or 0
        )

    rows = session.scalars(
        select(AuditLog)
        .where(
            AuditLog.action.in_(DECISION_ACTIONS),
            AuditLog.at < committed_before,
            AuditLog.at > committed_before - window,
        )
        .order_by(AuditLog.at)
        .limit(limit * 4)
    ).all()
    out: list[OrphanDecision] = []
    for row in rows:
        after = row.after or {}
        if not row.idempotency_key or row.tenant_id is None or "project_id" not in after:
            continue  # a legacy (pre-joined) decision: nothing to sweep
        if count(row, "PATCH_DECISION_SETTLED") or count(row, "SIGNAL_ABANDONED"):
            continue
        out.append(
            OrphanDecision(
                row.tenant_id,
                uuid.UUID(after["project_id"]),
                uuid.UUID(after["workflow_id"]),
                uuid.UUID(row.entity_id),
                row.action,
                row.idempotency_key,
                row.actor_id,
                after.get("reason"),
                count(row, "PATCH_DECISION_SWEPT"),
            )
        )
        if len(out) >= limit:
            break
    return out


@dataclass(frozen=True)
class OrphanRegen:
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    workflow_id: uuid.UUID
    macro_id: uuid.UUID
    sub_id: uuid.UUID | None
    run_id: uuid.UUID
    actor_id: str
    hint_chars: int
    attempts: int


def orphan_isatvon_regenerates(
    session: Session,
    committed_before: datetime,
    window: timedelta = timedelta(days=2),
    limit: int = 50,
) -> list[OrphanRegen]:
    """System job only: ISATVON regenerations that COMMITTED (`ISATVON_REGENERATE_STARTED` audit
    carrying the run id) but have no run row and no `_START_FAILED` / `_ABANDONED` marker (a crash
    between commit and start).
    """
    from sbam_api.audit.models import AuditLog

    def marked(row: AuditLog, action: str, run_id: str) -> int:
        return int(
            session.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(
                    AuditLog.action == action,
                    AuditLog.tenant_id == row.tenant_id,
                    AuditLog.after["run_id"].as_string() == run_id,
                )
            )
            or 0
        )

    rows = session.scalars(
        select(AuditLog)
        .where(
            AuditLog.action == "ISATVON_REGENERATE_STARTED",
            AuditLog.at < committed_before,
            AuditLog.at > committed_before - window,
        )
        .order_by(AuditLog.at)
        .limit(limit * 4)
    ).all()
    out: list[OrphanRegen] = []
    for row in rows:
        after = row.after or {}
        if row.tenant_id is None or not after.get("workflow_id") or not after.get("project_id"):
            continue  # written by the legacy path (start first): never an orphan
        run_id = str(after["run_id"])
        if session.get(TemporalRun, uuid.UUID(run_id)) is not None:
            continue
        if marked(row, "ISATVON_REGENERATE_START_FAILED", run_id) or marked(
            row, "ISATVON_REGENERATE_ABANDONED", run_id
        ):
            continue
        sub = after.get("sub_skill_id")
        out.append(
            OrphanRegen(
                row.tenant_id,
                uuid.UUID(after["project_id"]),
                uuid.UUID(after["workflow_id"]),
                uuid.UUID(row.entity_id),
                uuid.UUID(sub) if sub else None,
                uuid.UUID(run_id),
                row.actor_id,
                int(after.get("hint_chars") or 0),
                marked(row, "ISATVON_REGENERATE_SWEPT", run_id),
            )
        )
        if len(out) >= limit:
            break
    return out


@dataclass(frozen=True)
class OrphanNote:
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    workflow_id: uuid.UUID
    note_id: uuid.UUID


def orphan_notes(
    session: Session,
    committed_before: datetime,
    window: timedelta = timedelta(days=2),
    limit: int = 50,
) -> list[OrphanNote]:
    """System job only: Request-change notes (`REQUEST_CHANGE_NOTE` audit carrying `project_id`)
    with no outcome yet (still PROCESSING) committed before the cutoff."""
    from sbam_api.audit.models import AuditLog

    rows = session.scalars(
        select(AuditLog)
        .where(
            AuditLog.action == "REQUEST_CHANGE_NOTE",
            AuditLog.at < committed_before,
            AuditLog.at > committed_before - window,
        )
        .order_by(AuditLog.at)
        .limit(limit * 4)
    ).all()
    out: list[OrphanNote] = []
    for row in rows:
        after = row.after or {}
        if row.tenant_id is None or not after.get("project_id") or row.entity_id is None:
            continue  # written by the legacy path: no project id to sweep with
        outcomes = session.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.action == "REQUEST_CHANGE_OUTCOME",
                AuditLog.tenant_id == row.tenant_id,
                AuditLog.entity_id == row.entity_id,
                AuditLog.after["note_id"].as_string() == after["note_id"],
            )
        )
        if outcomes:
            continue
        out.append(
            OrphanNote(
                row.tenant_id,
                uuid.UUID(after["project_id"]),
                uuid.UUID(row.entity_id),
                uuid.UUID(after["note_id"]),
            )
        )
        if len(out) >= limit:
            break
    return out


@dataclass(frozen=True)
class OrphanNewVersion:
    action: (
        str  # the committed audit action (REQUEST_CHANGE_NEW_VERSION or WORKFLOW_PATCH_GENERATED)
    )
    tenant_id: uuid.UUID
    project_id: uuid.UUID
    workflow_id: uuid.UUID
    run_id: uuid.UUID
    actor_id: str
    key: str
    build: list[uuid.UUID]
    certified: list[uuid.UUID]
    attempts: int


NEW_VERSION_ACTIONS = ("REQUEST_CHANGE_NEW_VERSION", "WORKFLOW_PATCH_GENERATED")


def orphan_new_versions(
    session: Session,
    committed_before: datetime,
    window: timedelta = timedelta(days=2),
    limit: int = 50,
) -> list[OrphanNewVersion]:
    """System job only: PATCH versions started by a joined command (`NEW_VERSION_ACTIONS` audit
    carrying the restart's inputs) whose pipeline run was never recorded and that
    were not abandoned."""
    from sbam_api.audit.models import AuditLog

    def count(row: AuditLog, action: str, run_id: str) -> int:
        return int(
            session.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(
                    AuditLog.action == action,
                    AuditLog.tenant_id == row.tenant_id,
                    AuditLog.after["run_id"].as_string() == run_id,
                )
            )
            or 0
        )

    rows = session.scalars(
        select(AuditLog)
        .where(
            AuditLog.action.in_(NEW_VERSION_ACTIONS),
            AuditLog.at < committed_before,
            AuditLog.at > committed_before - window,
        )
        .order_by(AuditLog.at)
        .limit(limit * 4)
    ).all()
    out: list[OrphanNewVersion] = []
    for row in rows:
        after = row.after or {}
        if row.tenant_id is None or "build" not in after:
            continue  # written by the legacy path (start first): never an orphan
        run_id = str(after["run_id"])
        if session.get(TemporalRun, uuid.UUID(run_id)) is not None:
            continue
        if count(row, row.action + "_ABANDONED", run_id):
            continue
        out.append(
            OrphanNewVersion(
                row.action,
                row.tenant_id,
                uuid.UUID(after["project_id"]),
                uuid.UUID(after["workflow_id"]),
                uuid.UUID(run_id),
                row.actor_id,
                str(after["key"]),
                [uuid.UUID(i) for i in after["build"]],
                [uuid.UUID(i) for i in after["certified"]],
                count(row, row.action + "_SWEPT", run_id),
            )
        )
        if len(out) >= limit:
            break
    return out
