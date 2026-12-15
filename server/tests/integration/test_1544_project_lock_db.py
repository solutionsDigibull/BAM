"""#1544 on the Compose Postgres: a run row is inserted while a start route holds the project row.

`start_project_pipeline` locks the project (`get_for_update`) on its own session and keeps the lock
across the Temporal call, while `start_run` writes the `temporal_runs` row on the request's other
connection. That INSERT takes FOR KEY SHARE on the project row (the lineage foreign key, 0090), so
with FOR UPDATE it waited for `lock_timeout` and failed: the start answered 409 after the run had
begun. Real row locks, two connections. A scratch database migrated to head; dropped at the end."""

import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from sbam_api.core.ids import uuid7
from sbam_api.db.migrate import config
from sbam_api.db.repository import TenantContext
from sbam_api.db.session import make_engine, make_sessionmaker
from sbam_api.projects.models import Project
from sbam_api.projects.repository import ProjectRepository
from sbam_api.temporal.models import TemporalRun
from sbam_api.temporal.repository import TemporalRunRepository
from sbam_contracts.runs import RunState, SubjectType, TaskQueue
from sqlalchemy import pool, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from .tenant_seed import ensure_tenant
from .test_db import url

pytestmark = pytest.mark.integration

DB = f"sbam_1544_{uuid.uuid4().hex[:10]}"
TENANT = uuid.uuid4()
WAIT = "400ms"  # long enough to be a real wait, short enough for a test


@pytest.fixture(scope="module")
def monkeypatch_module() -> Iterator[pytest.MonkeyPatch]:
    with pytest.MonkeyPatch.context() as mp:
        yield mp


@pytest.fixture(scope="module")
def sessions(monkeypatch_module: pytest.MonkeyPatch) -> Iterator[sessionmaker[Session]]:
    admin = make_engine(url("postgres", "postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{DB}" OWNER sbam'))
    engine = make_engine(url(database=DB), poolclass=pool.NullPool)
    try:
        monkeypatch_module.setenv("DATABASE_URL", url(database=DB))
        command.upgrade(config(), "head")
        yield make_sessionmaker(engine)
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)'))
        admin.dispose()


def a_project(sessions: sessionmaker[Session]) -> uuid.UUID:
    with sessions() as s:
        ensure_tenant(s, TENANT)
        project = Project(tenant_id=TENANT, name=f"1544-{uuid.uuid4().hex[:6]}", status="ACTIVE")
        project.state = "KNOWLEDGE_FAILED"
        s.add(project)
        s.commit()
        return project.id


def a_run(project_id: uuid.UUID) -> TemporalRun:
    return TemporalRun(
        id=uuid7(),
        temporal_workflow_id=f"pipeline-{project_id}",
        temporal_run_id=uuid.uuid4().hex,
        type="ProjectPipeline",
        task_queue=TaskQueue.INGEST.value,  # where ProjectPipeline runs (PIPELINE_QUEUE)
        subject_type=SubjectType.PROJECT.value,
        subject_id=project_id,
        state=RunState.RUNNING.value,
        current_stage="knowledge",
    )


def wait_at_most(session: Session, wait: str) -> None:
    session.execute(text(f"SET LOCAL lock_timeout = '{wait}'"))


def test_1544_t03_a_run_row_is_inserted_while_the_project_row_is_locked(
    sessions: sessionmaker[Session],
) -> None:
    project_id = a_project(sessions)
    ctx = TenantContext(TENANT, project_id)
    with sessions() as route, sessions() as request:  # the lock session and the request's session
        assert ProjectRepository(route, ctx).get_for_update(project_id) is not None
        wait_at_most(request, WAIT)
        TemporalRunRepository(request, ctx).add(a_run(project_id))
        request.commit()  # FOR KEY SHARE of the foreign key does not wait for the route's lock
        route.rollback()
    with sessions() as s:
        count = s.execute(
            text("SELECT count(*) FROM sbam.temporal_runs WHERE project_id = :p"),
            {"p": project_id},
        ).scalar_one()
        assert count == 1


def test_1544_t04_a_second_locker_of_the_project_still_waits(
    sessions: sessionmaker[Session],
) -> None:
    project_id = a_project(sessions)
    ctx = TenantContext(TENANT, project_id)
    with sessions() as first, sessions() as second:
        assert ProjectRepository(first, ctx).get_for_update(project_id) is not None
        wait_at_most(second, WAIT)
        with pytest.raises(OperationalError, match="lock timeout"):
            ProjectRepository(second, ctx).get_for_update(project_id)  # a second start waits
        second.rollback()
        first.rollback()


def test_1544_t05_a_writer_holding_the_project_for_share_blocks_the_lock(
    sessions: sessionmaker[Session],
) -> None:
    project_id = a_project(sessions)
    ctx = TenantContext(TENANT, project_id)
    with sessions() as writer, sessions() as route:
        assert ProjectRepository(writer, ctx).get_shared(project_id) is not None  # a write
        wait_at_most(route, WAIT)
        with pytest.raises(OperationalError, match="lock timeout"):
            ProjectRepository(route, ctx).get_for_update(project_id)  # an archive waits for it
        route.rollback()
        writer.rollback()
