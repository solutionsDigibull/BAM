"""E13.2 `sandbox_runs` against the Compose Postgres: migration 0049 up and down, every row
constraint, the frozen trigger, tenant scoping, `claim` semantics and a race between claimers. A
scratch database is created and dropped. Needs `make up`; not part of the unit run."""

import itertools
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from alembic import command
from sbam_api.builds.models import CodeAttempt
from sbam_api.db.migrate import config
from sbam_api.db.repository import RowFrozen, TenantContext
from sbam_api.db.session import make_engine, make_sessionmaker
from sbam_api.isatvon.models import MacroSkill, SubSkill
from sbam_api.sandbox.models import SandboxRunRecord
from sbam_api.sandbox.repository import RunOutcome, SandboxRunRepository
from sbam_api.sow.models import SowVersion
from sbam_api.testgen.models import DatasetRow
from sbam_api.workflows.models import Workflow
from sbam_contracts.sandbox import FailureCategory, InfraReason, SandboxMode
from sqlalchemy import pool, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from .test_db import url
from .test_sow_approve_db import a_sow

pytestmark = pytest.mark.integration

DB = f"sbam_e132_{uuid.uuid4().hex[:10]}"
TENANT, OTHER = uuid.uuid4(), uuid.uuid4()
DIGEST = "sha256:" + "a" * 64
NOW = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)
PARENT = "0048_rate_windows"


@pytest.fixture(scope="module")
def sessions() -> Iterator[sessionmaker[Session]]:
    admin = make_engine(url("postgres", "postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{DB}" OWNER sbam'))
    engine = make_engine(url(database=DB), poolclass=pool.NullPool)
    try:
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("DATABASE_URL", url(database=DB))
            command.upgrade(config(), "head")
            maker = make_sessionmaker(engine)
            for tenant in (TENANT, OTHER):
                LINEAGE[tenant] = seed_lineage(maker, tenant)
            yield maker
            command.downgrade(config(), PARENT)  # 0049 undoes itself
            with engine.connect() as conn:
                found = conn.execute(text("SELECT to_regclass('sbam.sandbox_runs')")).scalar()
                trigger = conn.execute(
                    text("SELECT count(*) FROM pg_trigger WHERE tgname = 'sandbox_runs_frozen'")
                ).scalar()
            assert found is None and trigger == 0
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{DB}" WITH (FORCE)'))
        admin.dispose()


@dataclass(frozen=True)
class Lineage:
    """What a code attempt of one tenant hangs from: the composite foreign keys of 0090 want the
    tenant, its project, the workflow and the Sub-Skill to agree on one (tenant, project)."""

    project_id: uuid.UUID
    workflow_id: uuid.UUID
    macro_skill_id: uuid.UUID


LINEAGE: dict[uuid.UUID, Lineage] = {}  # tenant -> its lineage, filled by the `sessions` fixture
SUB_SKILL_NO = itertools.count(1)  # (macro skill, order) and (workflow, skill_id) are unique


def seed_lineage(maker: sessionmaker[Session], tenant: uuid.UUID) -> Lineage:
    """The tenant, a project of it with a SOW version, and a workflow with a macro skill."""
    project_id, _ = a_sow(maker, tenant)
    with maker() as s:
        version = s.scalars(select(SowVersion).where(SowVersion.project_id == project_id)).one()
        workflow = Workflow(
            tenant_id=tenant,
            project_id=project_id,
            sow_version_id=version.id,
            major=1,
            version="1.0.0",
            name="E13.2",
            created_by="SYSTEM",
        )
        workflow.state = "ISATVON_REVIEW"
        s.add(workflow)
        s.flush()
        macro = MacroSkill(
            tenant_id=tenant,
            project_id=project_id,
            workflow_id=workflow.id,
            sow_version_id=version.id,
            macro_category="MS01_Access",
            name="Access",
            description="Access.",
            order=1,
            sow_refs=[],
            validation_errors=[],
        )
        macro.state = "PENDING"
        s.add(macro)
        s.commit()
        return Lineage(project_id, workflow.id, macro.id)


def ctx(tenant: uuid.UUID = TENANT) -> TenantContext:
    return TenantContext(tenant_id=tenant, project_id=LINEAGE[tenant].project_id)


def attempt(session: Session, tenant: uuid.UUID = TENANT) -> uuid.UUID:
    lineage = LINEAGE[tenant]
    n = next(SUB_SKILL_NO)
    sub_skill = SubSkill(
        tenant_id=tenant,
        project_id=lineage.project_id,
        macro_skill_id=lineage.macro_skill_id,
        workflow_id=lineage.workflow_id,
        skill_id=f"MS01.{n}_Sandbox",
        skill_name="Sandbox",
        order=n,
        isatvon={},
        sow_refs=[],
        content_sha256="0" * 64,
    )
    sub_skill.state = "BUILDING"
    session.add(sub_skill)
    session.flush()
    row = CodeAttempt(
        tenant_id=tenant,
        project_id=lineage.project_id,
        workflow_id=lineage.workflow_id,
        sub_skill_id=sub_skill.id,
        build_no=1,
        cycle=0,
        attempt=0,
        template_name="python-tool",
        template_version="1.0.0",
        template_sha256="a" * 64,
        status="ASSEMBLED",
        bodies={},
        trace_id="t",
    )
    session.add(row)
    session.flush()
    return row.id


def a_dataset(session: Session, attempt_id: uuid.UUID) -> uuid.UUID:
    """A test dataset of the attempt's Sub-Skill: a run's dataset must be one of the tenant's."""
    parent = session.get(CodeAttempt, attempt_id)
    assert parent is not None
    row = DatasetRow(
        tenant_id=parent.tenant_id,
        project_id=parent.project_id,
        sub_skill_id=parent.sub_skill_id,
        version=1,
        sha256="0" * 64,
        created_by="SYSTEM",
    )
    session.add(row)
    session.flush()
    return row.id


def claim(
    repo: SandboxRunRepository,
    attempt_id: uuid.UUID,
    dataset: uuid.UUID,
    *,
    activity: str = "act-1",
    n: int = 1,
    when: datetime = NOW,
) -> Any:
    return repo.claim(
        code_attempt_id=attempt_id,
        dataset_id=dataset,
        mode=SandboxMode.CUBESANDBOX,
        runtime_digest=DIGEST,
        workflow_id="build-x",
        activity_id=activity,
        activity_attempt=n,
        now=when,
    )


def raw_row(attempt_id: uuid.UUID, dataset_id: uuid.UUID, **over: Any) -> SandboxRunRecord:
    values: dict[str, Any] = {
        "tenant_id": TENANT,
        "project_id": LINEAGE[TENANT].project_id,
        "code_attempt_id": attempt_id,
        "dataset_id": dataset_id,
        "run_no": 1,
        "mode": "CUBESANDBOX",
        "status": "STARTED",
        "runtime_digest": DIGEST,
        "truncated": False,
        "is_frozen": False,
        "temporal_workflow_id": "w",
        "activity_id": "a",
        "activity_attempt": 1,
        "started_at": NOW,
    }
    return SandboxRunRecord(**{**values, **over})


# --- the constraints each reject one wrong row ------------------------------------------------

FINISHED: dict[str, Any] = {"status": "FINISHED", "is_frozen": True, "finished_at": NOW}
BAD_ROWS = {
    "unknown mode": {"mode": "DOCKER"},
    "unknown status": {"status": "RUNNING"},
    "unknown failure category": {**FINISHED, "failure_category": "BOOM"},
    "unknown infra reason": {
        **FINISHED,
        "failure_category": "INFRA_ERROR",
        "infra_reason": "BAD_LUCK",
    },
    "run_no zero": {"run_no": 0},
    "negative duration": {"duration_ms": -1},
    "digest without prefix": {"runtime_digest": "a" * 64},
    "digest with wrong prefix": {"runtime_digest": "sha512:" + "a" * 64},
    "finished but not frozen": {"status": "FINISHED", "is_frozen": False, "finished_at": NOW},
    "started but frozen": {"is_frozen": True},
    "finished without finished_at": {"status": "FINISHED", "is_frozen": True},
    "started with finished_at": {"finished_at": NOW},
    "infra reason without INFRA_ERROR": {**FINISHED, "infra_reason": "HASH_MISMATCH"},
    "INFRA_ERROR without a reason": {**FINISHED, "failure_category": "INFRA_ERROR"},
    "TIMEOUT with an infra reason": {
        **FINISHED,
        "failure_category": "TIMEOUT",
        "infra_reason": "HASH_MISMATCH",
    },
    "outcome on a started run": {"failure_category": "TIMEOUT"},
    "exit code on a started run": {"exit_code": 0},
}


@pytest.mark.parametrize("name", list(BAD_ROWS))
def test_e13_2_the_database_refuses(sessions: sessionmaker[Session], name: str) -> None:
    with sessions() as session:
        aid = attempt(session)
        session.add(raw_row(aid, a_dataset(session, aid), **BAD_ROWS[name]))
        with pytest.raises(IntegrityError, match="violates check constraint"):
            session.flush()
        session.rollback()


def test_e13_2_the_database_accepts_the_two_legal_shapes(
    sessions: sessionmaker[Session],
) -> None:
    with sessions() as session:
        aid = attempt(session)
        dataset = a_dataset(session, aid)
        session.add(raw_row(aid, dataset))
        session.add(
            raw_row(
                aid,
                dataset,
                run_no=2,
                **FINISHED,
                failure_category="INFRA_ERROR",
                infra_reason="HOST_UNREACHABLE",
            )
        )
        session.add(raw_row(aid, dataset, run_no=3, **FINISHED, exit_code=0))
        session.flush()
        session.rollback()


def test_e13_2_a_code_attempt_must_exist(sessions: sessionmaker[Session]) -> None:
    with sessions() as session:
        dataset = a_dataset(session, attempt(session))  # everything but the code attempt exists
        session.add(raw_row(uuid.uuid4(), dataset))
        with pytest.raises(IntegrityError, match="code_attempt"):
            session.flush()
        session.rollback()


# --- finished evidence is immutable -----------------------------------------------------------


def test_e13_2_a_finished_run_cannot_be_changed_or_deleted(
    sessions: sessionmaker[Session],
) -> None:
    with sessions() as session:
        repo = SandboxRunRepository(session, ctx())
        aid = attempt(session)
        row = claim(repo, aid, a_dataset(session, aid)).row
        repo.finish(row, RunOutcome(exit_code=0, vm_id="vm-1"), NOW)
        session.commit()
        run_id = row.id
    with sessions() as session:
        repo = SandboxRunRepository(session, ctx())
        again = repo.get(run_id)
        assert again is not None and again.is_frozen and again.status == "FINISHED"
        with pytest.raises(RowFrozen):
            repo.finish(again, RunOutcome(failure_category=FailureCategory.TIMEOUT), NOW)
        session.rollback()
    with sessions() as session:
        for sql in (
            "UPDATE sbam.sandbox_runs SET exit_code = 1 WHERE id = :i",
            "UPDATE sbam.sandbox_runs SET is_frozen = false, status = 'STARTED',"
            " finished_at = NULL WHERE id = :i",  # try to un-finish it
            "UPDATE sbam.sandbox_runs SET failure_category = NULL WHERE id = :i",
            "DELETE FROM sbam.sandbox_runs WHERE id = :i",
        ):
            with pytest.raises(DBAPIError, match="frozen"):
                session.execute(text(sql), {"i": run_id})
            session.rollback()


# --- tenant scoping ---------------------------------------------------------------------------


def test_e13_2_another_tenant_cannot_see_a_run_and_may_reuse_the_key(
    sessions: sessionmaker[Session],
) -> None:
    with sessions() as session:
        aid = attempt(session)
        dataset = a_dataset(session, aid)
        mine = claim(SandboxRunRepository(session, ctx()), aid, dataset).row
        assert SandboxRunRepository(session, ctx(OTHER)).get(mine.id) is None
        assert SandboxRunRepository(session, ctx(OTHER)).of_attempt(aid) == []
        # the other tenant's own attempt and dataset (a dataset belongs to one tenant, 0090) number
        # their runs from 1 as well
        other_aid = attempt(session, OTHER)
        other_dataset = a_dataset(session, other_aid)
        other = claim(SandboxRunRepository(session, ctx(OTHER)), other_aid, other_dataset).row
        assert other.run_no == mine.run_no == 1
        session.rollback()


# --- claim ------------------------------------------------------------------------------------


def test_e13_2_a_new_claim_is_run_one_and_started(sessions: sessionmaker[Session]) -> None:
    with sessions() as session:
        repo = SandboxRunRepository(session, ctx())
        aid = attempt(session)
        c = claim(repo, aid, a_dataset(session, aid))
        assert (c.replay, c.row.run_no, c.row.status, c.row.is_frozen) == (
            False,
            1,
            "STARTED",
            False,
        )
        assert c.row.runtime_digest == DIGEST and c.row.mode == "CUBESANDBOX"
        session.rollback()


def test_e13_2_t07_a_retry_supersedes_the_stalled_run_and_the_stalled_run_cannot_finish(
    sessions: sessionmaker[Session],
) -> None:
    with sessions() as session:
        repo = SandboxRunRepository(session, ctx())
        aid = attempt(session)
        dataset = a_dataset(session, aid)
        first = claim(repo, aid, dataset, n=1).row
        repo.record_vm(first, "vm-first")
        second = claim(repo, aid, dataset, n=2, when=NOW.replace(minute=5)).row  # the retry
        assert second.run_no == 2 and second.status == "STARTED"
        session.flush()
        assert (first.status, first.failure_category, first.infra_reason, first.is_frozen) == (
            "FINISHED",
            "INFRA_ERROR",
            InfraReason.SUPERSEDED.value,
            True,
        )
        assert first.vm_id == "vm-first"  # the reaper still knows which VM to destroy
        session.commit()
        first_id = first.id
    # the stalled worker wakes up and reports: it meets the frozen row, nothing is overwritten
    with sessions() as session:
        repo = SandboxRunRepository(session, ctx())
        stale = repo.get(first_id)
        assert stale is not None
        with pytest.raises(RowFrozen):
            repo.finish(stale, RunOutcome(exit_code=0), NOW)
        session.rollback()


def test_e13_2_an_activity_that_already_finished_with_a_test_outcome_replays(
    sessions: sessionmaker[Session],
) -> None:
    with sessions() as session:
        repo = SandboxRunRepository(session, ctx())
        aid = attempt(session)
        dataset = a_dataset(session, aid)
        done = claim(repo, aid, dataset, activity="act-9").row
        repo.finish(done, RunOutcome(failure_category=FailureCategory.TIMEOUT, exit_code=1), NOW)
        replay = claim(repo, aid, dataset, activity="act-9", n=2)
        assert replay.replay is True and replay.row.id == done.id
        assert len(repo.of_attempt(aid, dataset)) == 1  # no second row
        session.rollback()


def test_e13_2_a_local_result_is_never_the_answer_of_a_certifying_worker(
    sessions: sessionmaker[Session],
) -> None:
    """The mode of a worker changed between two deliveries of one activity: the finished local run
    must not be handed back as the answer of a worker that certifies."""
    with sessions() as session:
        repo = SandboxRunRepository(session, ctx())
        aid = attempt(session)
        dataset = a_dataset(session, aid)
        local = repo.claim(
            code_attempt_id=aid,
            dataset_id=dataset,
            mode=SandboxMode.LOCAL_DOCKER_NONCERT,
            runtime_digest=DIGEST,
            workflow_id="build-x",
            activity_id="act-m",
            activity_attempt=1,
            now=NOW,
        ).row
        repo.finish(local, RunOutcome(failure_category=None, exit_code=0), NOW)
        again = claim(repo, aid, dataset, activity="act-m", n=2)  # CUBESANDBOX
        assert again.replay is False and again.row.id != local.id and again.row.run_no == 2
        assert again.row.mode == "CUBESANDBOX"
        session.rollback()


def test_e13_2_t02_the_certification_query_never_accepts_a_local_run(
    sessions: sessionmaker[Session],
) -> None:
    """E13.2-T02's last step: whatever a local-docker run reports, certification asks for a run on
    the certifying host and gets nothing."""
    with sessions() as session:
        repo = SandboxRunRepository(session, ctx())
        aid = attempt(session)
        dataset = a_dataset(session, aid)

        def finished(mode: SandboxMode, outcome: RunOutcome, activity: str) -> None:
            row = repo.claim(
                code_attempt_id=aid, dataset_id=dataset, mode=mode, runtime_digest=DIGEST,
                workflow_id="build-x", activity_id=activity, activity_attempt=1, now=NOW,
            ).row  # fmt: skip
            repo.finish(row, outcome, NOW)

        passed = RunOutcome(failure_category=None, exit_code=0)
        finished(SandboxMode.LOCAL_DOCKER_NONCERT, passed, "a-local")
        assert (
            repo.certifying_pass(aid) is None
        )  # a clean local pass is not evidence for certification
        finished(
            SandboxMode.CUBESANDBOX,
            RunOutcome(failure_category=FailureCategory.TIMEOUT, exit_code=1),
            "a-cube-fail",
        )
        assert (
            repo.certifying_pass(aid) is None
        )  # a certifying run that failed is not a pass either
        finished(
            SandboxMode.CUBESANDBOX,
            RunOutcome(
                failure_category=FailureCategory.INFRA_ERROR,
                infra_reason=InfraReason.HOST_UNREACHABLE,
            ),
            "a-cube-infra",
        )
        assert repo.certifying_pass(aid) is None
        finished(SandboxMode.CUBESANDBOX, passed, "a-cube-pass")
        found = repo.certifying_pass(aid)
        assert found is not None and found.mode == "CUBESANDBOX" and found.failure_category is None
        assert (
            repo.certifying_pass(aid, uuid.uuid4()) is None
        )  # another dataset's pass is not this one's
        assert (
            SandboxRunRepository(session, ctx(OTHER)).certifying_pass(aid) is None
        )  # tenant scoped
        session.rollback()


def test_e13_2_an_infra_failure_is_never_replayed_it_is_rerun(
    sessions: sessionmaker[Session],
) -> None:
    with sessions() as session:
        repo = SandboxRunRepository(session, ctx())
        aid = attempt(session)
        dataset = a_dataset(session, aid)
        failed = claim(repo, aid, dataset, activity="act-3").row
        repo.finish(
            failed,
            RunOutcome(
                failure_category=FailureCategory.INFRA_ERROR,
                infra_reason=InfraReason.HOST_UNREACHABLE,
            ),
            NOW,
        )
        retry = claim(repo, aid, dataset, activity="act-3", n=2)
        assert retry.replay is False and retry.row.run_no == 2
        session.rollback()


def test_e13_2_a_clean_pass_of_another_activity_does_not_replay_for_this_one(
    sessions: sessionmaker[Session],
) -> None:
    with sessions() as session:
        repo = SandboxRunRepository(session, ctx())
        aid = attempt(session)
        dataset = a_dataset(session, aid)
        old = claim(repo, aid, dataset, activity="act-old").row
        repo.finish(old, RunOutcome(exit_code=0), NOW)
        fresh = claim(repo, aid, dataset, activity="act-new")
        assert fresh.replay is False and fresh.row.run_no == 2  # a re-run is new evidence
        session.rollback()


def test_e13_2_finish_computes_duration_when_the_caller_gives_none(
    sessions: sessionmaker[Session],
) -> None:
    with sessions() as session:
        repo = SandboxRunRepository(session, ctx())
        aid = attempt(session)
        row = claim(repo, aid, a_dataset(session, aid)).row
        repo.finish(row, RunOutcome(exit_code=0), NOW.replace(second=7))
        assert row.duration_ms == 7000
        session.rollback()


def test_e13_2_an_empty_digest_or_a_forged_one_cannot_be_claimed(
    sessions: sessionmaker[Session],
) -> None:
    with sessions() as session:
        repo = SandboxRunRepository(session, ctx())
        aid = attempt(session)
        for bad in ("", "latest", "sha256:" + "A" * 64, "sha256:" + "a" * 64 + "\n"):
            with pytest.raises(ValueError):
                repo.claim(
                    code_attempt_id=aid,
                    dataset_id=uuid.uuid4(),
                    mode=SandboxMode.CUBESANDBOX,
                    runtime_digest=bad,
                    workflow_id="w",
                    activity_id="a",
                    activity_attempt=1,
                    now=NOW,
                )
        session.rollback()


# --- the race ---------------------------------------------------------------------------------


def test_e13_2_t07_racing_claimers_leave_at_most_one_live_run_and_unique_numbers(
    sessions: sessionmaker[Session],
) -> None:
    """Sixteen activity attempts claim the same (code attempt, dataset), four at a time. Whatever
    the order, run numbers are unique and contiguous, and no more than one run is STARTED when they
    are done. Four: the `sbam` role this connects as is capped at 5 connections (compose/postgres/
    roles.sh), so sixteen threads at once fail with "too many connections for role".
    """
    with sessions() as session:
        aid = attempt(session)
        dataset = a_dataset(session, aid)
        session.commit()

    def one(i: int) -> int | str:
        with sessions() as session:
            try:
                row = claim(
                    SandboxRunRepository(session, ctx()), aid, dataset, activity=f"a{i}", n=i
                ).row
                session.commit()
                return int(row.run_no)
            except Exception as exc:
                session.rollback()
                return f"{type(exc).__name__}: {exc}"

    # TEMPORARY accommodation, tracked in #1499 (not the intended design): 16 claims, 4 at a
    # time, because this connects as the owner role `sbam`, which has CONNECTION LIMIT 5
    # (compose/postgres/roles.sh, #1493). The runtime claim path runs as `sbam_app`; until the
    # race is re-pointed there, it under-exercises real contention.
    with ThreadPoolExecutor(max_workers=4) as pool_:
        results = list(pool_.map(one, range(16)))
    errors = [r for r in results if isinstance(r, str)]
    assert errors == [], errors
    with sessions() as session:
        rows = SandboxRunRepository(session, ctx()).of_attempt(aid, dataset)
        numbers = [r.run_no for r in rows]
        assert numbers == list(range(1, len(rows) + 1)), numbers
        live = [r for r in rows if r.status == "STARTED"]
        assert len(live) <= 1, [(r.run_no, r.activity_id) for r in live]
        assert len(rows) == 16 and len(set(results)) == 16
