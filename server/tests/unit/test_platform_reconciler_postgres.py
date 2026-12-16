# ruff: noqa: S106
"""E1.7 reconciler, on real PostgreSQL through the restricted platform-job LOGIN: the stale RUNNING
listing is a genuinely cross-tenant read (every tenant, one coherent oldest-first batch), so it goes
through `bam_platform.stale_temporal_runs_v1` rather than a per-tenant JOB session."""

import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from sbam_api.core.ids import uuid7
from sbam_api.tenancy.principal_security_sql import install_registry
from sbam_api.tenancy.provisioning import install_barriers, install_platform_interface
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import DSN, migrate

pytest_plugins = ("test_project_tenant_root_postgres",)
T1, T2 = uuid.uuid4(), uuid.uuid4()
JOB, WS = "bam_pj_rc", "bam_ws_rc"
NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)


def _tenant(conn: Any, tid: uuid.UUID, name: str) -> None:
    conn.execute(
        "INSERT INTO sbam.tenants(id,name,status,row_version) VALUES(%s,%s,'ACTIVE',1)", (tid, name)
    )


def _project(conn: Any, tid: uuid.UUID, pid: uuid.UUID) -> None:
    conn.execute(
        "INSERT INTO sbam.projects(id,tenant_id,name,state,status,row_version) "
        "VALUES(%s,%s,%s,'IDLE','ACTIVE',1)",
        (pid, tid, f"fixture-{pid}"),
    )


def _run(
    conn: Any,
    tid: uuid.UUID,
    pid: uuid.UUID,
    *,
    state: str = "RUNNING",
    age_minutes: int = 10,
    stage: str | None = "ingest",
    deleted: bool = False,
) -> uuid.UUID:
    rid = uuid7()  # the routine orders by id, same as unfinished_runs(): must be time-ordered
    conn.execute(
        "INSERT INTO sbam.temporal_runs(id,tenant_id,project_id,temporal_workflow_id,"
        "temporal_run_id,type,task_queue,subject_type,subject_id,state,current_stage,row_version,"
        "created_at,deleted_at) VALUES(%s,%s,%s,%s,%s,'ProjectPipeline','sbam-ingest','project',"
        "%s,%s,%s,1,%s::timestamptz - make_interval(mins=>%s),%s)",
        (
            rid,
            tid,
            pid,
            f"pipeline-{pid}",
            f"run-{rid}",
            pid,
            state,
            stage,
            NOW,
            age_minutes,
            NOW if deleted else None,
        ),
    )
    return rid


def _as(root_db: str, login: str, password: str) -> Any:
    base: dict[str, Any] = dict(psycopg.conninfo.conninfo_to_dict(root_db))
    base.update(user=login, password=password)
    return psycopg.connect(autocommit=True, **base)


@pytest.fixture
def platform(root_db: str):  # type: ignore[no-untyped-def]
    assert DSN is not None
    migrate(root_db, "upgrade", "head")
    with psycopg.connect(DSN, autocommit=True) as root:
        for role in ("bam_guard_owner", "bam_platform_owner", JOB, WS):
            assert not root.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone()
        root.execute("CREATE ROLE bam_guard_owner NOLOGIN NOSUPERUSER NOBYPASSRLS")
    engine = create_engine(
        root_db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    try:
        with engine.begin() as conn:
            install_registry(conn)
            install_barriers(conn)
            install_platform_interface(
                conn, job_login=JOB, password="j", workspace_login=WS, workspace_password="w"
            )
        yield root_db
    finally:
        engine.dispose()
        with psycopg.connect(root_db, autocommit=True) as conn:
            for role in ("bam_guard_owner", "bam_platform_owner", JOB, WS):
                conn.execute(f"DROP OWNED BY {role} CASCADE")
        with psycopg.connect(DSN, autocommit=True) as root:
            for role in ("bam_guard_owner", "bam_platform_owner", JOB, WS):
                root.execute(f"DROP ROLE IF EXISTS {role}")


def test_rc_pg01_lists_running_rows_of_every_tenant_past_cutoff_oldest_first(platform: str) -> None:
    with psycopg.connect(platform, autocommit=True) as conn:
        _tenant(conn, T1, "A")
        _tenant(conn, T2, "B")
        p1, p2, p3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        _project(conn, T1, p1)
        _project(conn, T1, p2)
        _project(conn, T2, p3)
        stale_old = _run(conn, T1, p1, age_minutes=10)
        time.sleep(0.01)  # id is a uuid7: a real gap makes "oldest id first" deterministic below
        stale_newer = _run(conn, T2, p3, age_minutes=5)
        _run(conn, T1, p2, age_minutes=10, state="COMPLETED")  # not RUNNING: excluded
        _run(conn, T1, p1, age_minutes=1)  # too young: excluded
        _run(conn, T2, p3, age_minutes=10, deleted=True)  # soft-deleted: excluded
    with _as(platform, JOB, "j") as job:
        rows = job.execute(
            "SELECT tenant_id,project_id,temporal_workflow_id,temporal_run_id,current_stage "
            "FROM bam_platform.stale_temporal_runs_v1(%s::timestamptz,100)",
            (NOW - timedelta(minutes=3),),
        ).fetchall()
    found = {(r[0], r[1], r[3]) for r in rows}
    assert found == {(T1, p1, f"run-{stale_old}"), (T2, p3, f"run-{stale_newer}")}
    assert rows[0][3] == f"run-{stale_old}"  # oldest id (uuid7) first


def test_rc_pg02_batch_limit_is_honoured_and_the_cutoff_is_bounded(platform: str) -> None:
    with psycopg.connect(platform, autocommit=True) as conn:
        _tenant(conn, T1, "A")
        p1 = uuid.uuid4()
        _project(conn, T1, p1)
        for _ in range(5):
            _run(conn, T1, p1, age_minutes=10)
    with _as(platform, JOB, "j") as job:
        rows = job.execute(
            "SELECT * FROM bam_platform.stale_temporal_runs_v1(%s::timestamptz,2)",
            (NOW - timedelta(minutes=3),),
        ).fetchall()
        assert len(rows) == 2
        for bad in (0, 501, -1):
            with pytest.raises(psycopg.errors.InvalidParameterValue):
                job.execute(
                    "SELECT * FROM bam_platform.stale_temporal_runs_v1(%s::timestamptz,%s)",
                    (NOW, bad),
                )
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            job.execute("SELECT * FROM bam_platform.stale_temporal_runs_v1(NULL,10)")


def test_rc_pg03_the_login_has_no_table_access_and_only_the_reviewed_routine(
    platform: str,
) -> None:
    with _as(platform, JOB, "j") as job:
        for sql in (
            "SELECT * FROM sbam.temporal_runs",
            "UPDATE sbam.temporal_runs SET state='FAILED'",
            "DELETE FROM sbam.temporal_runs",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                job.execute(sql)
    with _as(platform, WS, "w") as ws:  # the workspace-resolution LOGIN gets none of this either
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            ws.execute("SELECT * FROM bam_platform.stale_temporal_runs_v1(now(),10)")
