"""`temporal_runs`: the mirror of Temporal executions that the UI polls (TD §7, §13.1, E1.7).

One row per execution (`temporal_workflow_id` + `temporal_run_id`). The API inserts it right after
a successful start; workers update `state` / `current_stage` / `last_error`; the reconciler repairs
rows whose last update was lost. Terminal states are final.
"""

import uuid
from datetime import datetime

from sbam_contracts.runs import RunState, SubjectType
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,  # noqa: TID251 - constant partial-index DDL fragments, not a query
)
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import SCHEMA, Base, ProjectOwned, TenantOwned, scope_key, status_check


class TemporalRun(ProjectOwned, Base):
    __tablename__ = "temporal_runs"
    __table_args__ = (
        scope_key(),
        UniqueConstraint("temporal_workflow_id", "temporal_run_id"),
        status_check(RunState, column="state"),
        status_check(SubjectType, column="subject_type"),
    )

    temporal_workflow_id: Mapped[str] = mapped_column(String(200), index=True)
    temporal_run_id: Mapped[str] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(100))
    task_queue: Mapped[str] = mapped_column(String(32))
    subject_type: Mapped[str] = mapped_column(String(32))
    subject_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    state: Mapped[str] = mapped_column(String(16), index=True)
    current_stage: Mapped[str | None] = mapped_column(String(100))
    last_error: Mapped[str | None] = mapped_column(String(500))


JOB_AUTHORITY_CLASSES = ("TENANT_DURABLE", "USER_ATTRIBUTED", "SESSION_BOUND")
JOB_REVOKE_REASONS = (
    "cancelled",
    "tenant_suspended",
    "project_archived",
    "origin_user_disabled",
    "session_revoked",
    "lease_expired",
    "erased",
)


class JobRunGrant(ProjectOwned, Base):
    """`job_run_grants`: the RUN's authority (docs/security/job-authority.md), not a human session.

    One row per execution, created in the same transaction as its `temporal_runs` row. A job
    activity is authorized by `bam_auth.job_run_capture_v1`, which holds tenant, project and this
    row FOR SHARE to COMMIT; every revocation writer takes the same rows FOR UPDATE in the same
    order. Written ONLY by the
    reviewed `bam_auth` routines (no runtime principal has DML)."""

    __tablename__ = "job_run_grants"
    __table_args__ = (
        scope_key(),
        UniqueConstraint("tenant_id", "temporal_workflow_id", "temporal_run_id"),
        UniqueConstraint(
            "tenant_id", "id", name="uq_job_run_grants_tenant_id_id"
        ),  # composite FK target (lineage)
        CheckConstraint(
            "authority_class IN ('TENANT_DURABLE','USER_ATTRIBUTED','SESSION_BOUND')",
            name="authority_class_valid",
        ),
        CheckConstraint(
            "(authority_class = 'TENANT_DURABLE') OR origin_user_id IS NOT NULL",
            name="origin_user_for_attributed",
        ),
        CheckConstraint(
            "(authority_class = 'SESSION_BOUND') = (origin_admission_id IS NOT NULL)",
            name="admission_only_for_session_bound",
        ),
        CheckConstraint(
            "lease_until > started_at AND lease_until <= max_until", name="lease_window"
        ),
        CheckConstraint("(revoked_at IS NULL) = (revoke_reason IS NULL)", name="revocation_pair"),
        CheckConstraint(
            "revoke_reason IS NULL OR revoke_reason IN ('cancelled','tenant_suspended',"
            "'project_archived','origin_user_disabled','session_revoked','lease_expired','erased')",
            name="revoke_reason_valid",
        ),
        CheckConstraint("revision >= 1", name="revision_positive"),
        CheckConstraint(
            "(recovery_generation IS NULL) = (deployment_id IS NULL) AND "
            "(recovery_generation IS NULL OR recovery_generation >= 0)",
            name="recovery_pair",
        ),
        CheckConstraint(
            "authority_class <> 'SESSION_BOUND' OR project_id IS NOT NULL",
            name="session_bound_has_project",
        ),
    )

    # NULL = a tenant-scope run (TENANT_DURABLE / USER_ATTRIBUTED only; migration 0110).
    project_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True, nullable=True)  # type: ignore[assignment]
    temporal_workflow_id: Mapped[str] = mapped_column(String(200))
    temporal_run_id: Mapped[str] = mapped_column(String(64))
    authority_class: Mapped[str] = mapped_column(String(16))
    origin_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    # SESSION_BOUND only: the admission whose live session this run acts with.
    origin_admission_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    lease_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    max_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(String(24))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    # The recovery permit stamped at mint (RF1/RF2); NULL = minted before the fence: capture
    # refuses it.
    recovery_generation: Mapped[int | None] = mapped_column(BigInteger)
    deployment_id: Mapped[str | None] = mapped_column(Text)


class JobOperation(TenantOwned, Base):
    """`job_operations`: the append-only journal of one activity of one run (idempotency + audit).

    Unique per (tenant, grant, activity): a retry of a committed activity is a REPLAY that
    returns the retained outcome, never a second effect. The fingerprint binds the command and its
    payload."""

    __tablename__ = "job_operations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "grant_id", "activity_id"),
        CheckConstraint("outcome IN ('allow','deny')", name="outcome_valid"),
        # Portable length check so the ORM metadata also builds on SQLite (the API test fixtures).
        # The hex-only regex `~ '^[0-9a-f]{64}$'` is enforced by migration 0106 and by
        # `bam_auth.job_run_capture_v1` on Postgres.
        CheckConstraint("length(fingerprint) = 64", name="fingerprint_sha256"),
    )

    grant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA}.job_run_grants.id"))
    activity_id: Mapped[str] = mapped_column(String(200))
    fingerprint: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(8))
    reason: Mapped[str] = mapped_column(String(64))


class JobSpawnPolicy(Base):
    """`job_spawn_policy`: which parent scope may spawn which child scope (platform catalog,
    routine-read only)."""

    __tablename__ = "job_spawn_policy"
    __table_args__ = (
        # `~` is PostgreSQL-only: the SQLite test fixtures build metadata with create_all (the
        # migration enforces it).
        CheckConstraint(
            "parent_scope ~ '^[a-z][a-z_]{0,47}$' AND child_scope ~ '^[a-z][a-z_]{0,47}$'",
            name="scope_shape",
        ).ddl_if(dialect="postgresql"),
    )

    parent_scope: Mapped[str] = mapped_column(String(48), primary_key=True)
    child_scope: Mapped[str] = mapped_column(String(48), primary_key=True)


class JobRunLineage(TenantOwned, Base):
    """`job_run_lineage`: the run tree of one grant (ROOT/BOUND rows by run id, INTENT rows by
    workflow id). Written ONLY by the reviewed `bam_auth` routines; a descendant acts under its
    grant only if BOUND here.
    """

    __tablename__ = "job_run_lineage"
    __table_args__ = (
        CheckConstraint("state IN ('INTENT','BOUND')", name="state_valid"),
        CheckConstraint("(state = 'BOUND') = (run_id IS NOT NULL)", name="run_iff_bound"),
        CheckConstraint(
            "(state = 'INTENT') = (expected_run_id IS NOT NULL)", name="intent_expects_run"
        ),
        CheckConstraint(
            "state <> 'INTENT' OR (parent_workflow_id IS NOT NULL AND parent_run_id IS NOT NULL)",
            name="intent_has_parent",
        ),
        CheckConstraint(
            "(parent_workflow_id IS NULL) = (parent_run_id IS NULL)", name="parent_pair"
        ),
        CheckConstraint("operation_scope ~ '^[a-z][a-z_]{0,47}$'", name="scope_shape").ddl_if(
            dialect="postgresql"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "grant_id"],
            [f"{SCHEMA}.job_run_grants.tenant_id", f"{SCHEMA}.job_run_grants.id"],
            name="fk_job_run_lineage_tenant_grant",
            ondelete="RESTRICT",
        ),
        Index("ix_job_run_lineage_grant_id", "tenant_id", "grant_id"),
        Index(
            "uq_job_run_lineage_run",
            "tenant_id",
            "workflow_id",
            "run_id",
            unique=True,
            postgresql_where=text("run_id IS NOT NULL"),
            sqlite_where=text("run_id IS NOT NULL"),
        ),
        Index(
            "uq_job_run_lineage_intent",
            "tenant_id",
            "workflow_id",
            unique=True,
            postgresql_where=text("state = 'INTENT'"),
            sqlite_where=text("state = 'INTENT'"),
        ),
    )

    grant_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    workflow_id: Mapped[str] = mapped_column(String(200))
    run_id: Mapped[str | None] = mapped_column(String(64))
    expected_run_id: Mapped[str | None] = mapped_column(String(64))
    parent_workflow_id: Mapped[str | None] = mapped_column(String(200))
    parent_run_id: Mapped[str | None] = mapped_column(String(64))
    operation_scope: Mapped[str] = mapped_column(String(48))
    state: Mapped[str] = mapped_column(String(8))


class JobSystemScope(Base):
    """`job_system_scopes`: the system workloads that may self-start a TENANT_DURABLE run
    (migration-seeded, routine-read only)."""

    __tablename__ = "job_system_scopes"
    __table_args__ = (
        CheckConstraint("scope ~ '^[a-z][a-z_]{0,47}$'", name="scope_shape").ddl_if(
            dialect="postgresql"
        ),
        CheckConstraint("max_seconds BETWEEN 60 AND 86400", name="max_seconds"),
    )

    scope: Mapped[str] = mapped_column(String(48), primary_key=True)
    max_seconds: Mapped[int] = mapped_column(Integer)
    project_required: Mapped[bool] = mapped_column(Boolean)
