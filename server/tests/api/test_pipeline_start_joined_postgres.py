# ruff: noqa: E501
"""Commit-first pipeline start on the joined command, with its sweep, on real PostgreSQL.

Template for every Temporal-coupled writer: (1) state + audit + journal commit atomically with a server-generated
run id, (2) Temporal starts OUTSIDE the lock with the deterministic id, (3) a rejected start is compensated to a
retryable failed state, (4) a committed-but-unstarted start is re-driven by the sweep (bounded), (5) a racing
double start is harmless (the deterministic id + FAIL policy)."""

import asyncio
import time
import uuid
from datetime import timedelta
from typing import Any

from joined_pg_harness import (
    World,
    _gated,
    as_temporal_client,
    assert_command_evidence,
    assert_no_command_evidence,
    enroll,
    fde_token,
    joined,
    key,
    revoke_all,
    scalar,
    seed_fde_project,
    world,
)
from sbam_api.db.session import make_sessionmaker
from sbam_workers import mirror
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError, RPCStatusCode
from test_ingest_joined_postgres import _seed_document


class _Handle:
    def __init__(self, run_id: str) -> None:
        self.result_run_id = run_id
        self.first_execution_run_id = run_id


class FakeTemporal:
    """Deterministic-id semantics of Temporal: a second start of a live id fails; unknown ids are NOT_FOUND."""

    def __init__(self, reject: bool = False) -> None:
        self.reject = reject
        self.started: dict[str, Any] = {}

    async def start_workflow(self, workflow: str, inp: Any, *, id: str, **_: Any) -> _Handle:
        if self.reject:
            raise RPCError("unavailable", RPCStatusCode.UNAVAILABLE, b"")
        if id in self.started:
            raise WorkflowAlreadyStartedError(id, workflow, run_id="r")
        self.started[id] = inp
        return _Handle("tmp-" + uuid.uuid4().hex[:12])

    def get_workflow_handle(self, id: str, **_: Any) -> Any:
        started = self.started

        class H:
            async def describe(self) -> Any:
                if id not in started:
                    raise RPCError("not found", RPCStatusCode.NOT_FOUND, b"")
                return type("D", (), {"run_id": "tmp-linked"})()

        return H()


def _owner_sessions(world: World):  # type: ignore[no-untyped-def]
    url = make_url(world.dsn).set(drivername="postgresql+psycopg", database=world.database)
    return make_sessionmaker(create_engine(url.render_as_string(hide_password=False)))


def _start(world: World, token: str, pid: str, k: str) -> Any:
    return _gated(
        world, "POST", f"/projects/{pid}/pipeline/start", token, headers={"Idempotency-Key": k}
    )


def _setup(world: World, name: str):  # type: ignore[no-untyped-def]
    fde, pid = seed_fde_project(world, name)
    _seed_document(world, pid)
    token = fde_token(world, fde, name.lower())
    enroll(world, token)
    return fde, pid, token


def test_pip01_commit_first_then_start_outside_the_lock(world: World) -> None:
    _fde, pid, token = _setup(world, "Pip01")
    fake = FakeTemporal()
    world.gated_app.state.temporal = fake
    with joined(world):
        k = key("op-pip01")
        res = _start(world, token, pid, k)
        assert res.status_code == 202, res.text
    assert scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid,)) == "INGESTING"
    assert_command_evidence(world, "pipeline_start", k)
    run_id = res.json()["run"]["id"]
    assert fake.started[f"pipeline-{pid}"].run_id == uuid.UUID(
        run_id
    )  # the committed id is the workflow input's
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (run_id,)) == 1
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='PIPELINE_STARTED' AND after->>'run_id'=%s",
            (run_id,),
        )
        == 1
    )


def test_pip02_rejected_start_is_compensated_to_a_retryable_failed_state(world: World) -> None:
    _fde, pid, token = _setup(world, "Pip02")
    world.gated_app.state.temporal = FakeTemporal(reject=True)
    with joined(world):
        res = _start(world, token, pid, key("op-pip02"))
        assert res.status_code == 503, res.text
    assert (
        scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid,)) == "INGESTION_FAILED"
    )  # retryable, not stuck
    world.gated_app.state.temporal = FakeTemporal()
    time.sleep(0.1)
    with joined(world):
        again = _start(world, token, pid, key("op-pip02b"))
        assert again.status_code == 202, again.text
    assert scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid,)) == "INGESTING"


def test_pip03_committed_but_unstarted_is_swept_started_once_and_not_restarted(
    world: World,
) -> None:
    from sbam_api.identity.joined_runtime import JoinedCommandRuntime
    from sbam_api.pipeline.joined import commit_start
    from test_joined_route_postgres import _runtime

    fde, pid, _token = _setup(world, "Pip03")
    from sbam_api.core.auth import CurrentUser

    user = CurrentUser(
        user_id=fde,
        keycloak_sub=str(fde),
        tenant_id=__import__("joined_pg_harness").TENANT_A,
        roles=frozenset({"sbam-fde"}),
        session_id="pip03",
        client_id="sbam-fde",
        acr="1",
        email="f@example.test",
        email_verified=True,
        auth_time=int(time.time()),
        assigned_project_ids=frozenset({uuid.UUID(pid)}),
    )
    committed = commit_start(
        _runtime(world), user, uuid.UUID(pid), key("op-pip03"), "corr-pip03", True
    )  # "crash" before Temporal
    assert scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid,)) == "INGESTING"
    assert (
        scalar(
            world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (committed.pending.id,)
        )
        == 0
    )
    mirror.configure(_owner_sessions(world))
    fake = FakeTemporal()
    assert asyncio.run(mirror.start_orphans(as_temporal_client(fake), older_than=timedelta(0))) >= 1
    assert (
        fake.started[f"pipeline-{pid}"].run_id == committed.pending.id
    )  # same id the commit recorded
    assert (
        scalar(
            world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (committed.pending.id,)
        )
        == 1
    )
    before = len(fake.started)
    asyncio.run(
        mirror.start_orphans(as_temporal_client(fake), older_than=timedelta(0))
    )  # nothing left to drive
    assert len(fake.started) == before


def test_pip04_a_permanently_rejected_start_is_bounded_then_compensated(world: World) -> None:
    from sbam_api.core.auth import CurrentUser
    from sbam_api.pipeline.joined import commit_start
    from test_joined_route_postgres import _runtime

    fde, pid, _token = _setup(world, "Pip04")
    user = CurrentUser(
        user_id=fde,
        keycloak_sub=str(fde),
        tenant_id=__import__("joined_pg_harness").TENANT_A,
        roles=frozenset({"sbam-fde"}),
        session_id="pip04",
        client_id="sbam-fde",
        acr="1",
        email="f@example.test",
        email_verified=True,
        auth_time=int(time.time()),
        assigned_project_ids=frozenset({uuid.UUID(pid)}),
    )
    committed = commit_start(
        _runtime(world), user, uuid.UUID(pid), key("op-pip04"), "corr-pip04", True
    )
    mirror.configure(_owner_sessions(world))
    rejecting = FakeTemporal(reject=True)
    for _ in range(mirror.MAX_START_ATTEMPTS + 2):
        asyncio.run(mirror.start_orphans(as_temporal_client(rejecting), older_than=timedelta(0)))
    assert (
        scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid,)) == "INGESTION_FAILED"
    )
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='PIPELINE_START_ABANDONED' AND after->>'run_id'=%s",
            (str(committed.pending.id),),
        )
        == 1
    )
    assert (
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action='PIPELINE_START_SWEPT' AND after->>'run_id'=%s",
            (str(committed.pending.id),),
        )
        == mirror.MAX_START_ATTEMPTS
    )


def test_pip05_a_sweep_racing_the_inline_start_fails_harmlessly(world: World) -> None:
    from sbam_api.core.auth import CurrentUser
    from sbam_api.pipeline.joined import commit_start
    from test_joined_route_postgres import _runtime

    fde, pid, _token = _setup(world, "Pip05")
    user = CurrentUser(
        user_id=fde,
        keycloak_sub=str(fde),
        tenant_id=__import__("joined_pg_harness").TENANT_A,
        roles=frozenset({"sbam-fde"}),
        session_id="pip05",
        client_id="sbam-fde",
        acr="1",
        email="f@example.test",
        email_verified=True,
        auth_time=int(time.time()),
        assigned_project_ids=frozenset({uuid.UUID(pid)}),
    )
    commit_start(_runtime(world), user, uuid.UUID(pid), key("op-pip05"), "corr-pip05", True)
    mirror.configure(_owner_sessions(world))

    class Racing(FakeTemporal):
        """describe says NOT_FOUND, but the inline start wins the id before the sweep's own start."""

        async def start_workflow(self, workflow: str, inp: Any, *, id: str, **kw: Any) -> Any:
            raise WorkflowAlreadyStartedError(id, workflow, run_id="r")

    assert (
        asyncio.run(mirror.start_orphans(as_temporal_client(Racing()), older_than=timedelta(0)))
        == 0
    )
    assert (
        scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid,)) == "INGESTING"
    )  # untouched


def test_pip06_started_but_unrecorded_execution_is_linked_not_restarted(world: World) -> None:
    from sbam_api.core.auth import CurrentUser
    from sbam_api.pipeline.joined import commit_start
    from test_joined_route_postgres import _runtime

    fde, pid, _token = _setup(world, "Pip06")
    user = CurrentUser(
        user_id=fde,
        keycloak_sub=str(fde),
        tenant_id=__import__("joined_pg_harness").TENANT_A,
        roles=frozenset({"sbam-fde"}),
        session_id="pip06",
        client_id="sbam-fde",
        acr="1",
        email="f@example.test",
        email_verified=True,
        auth_time=int(time.time()),
        assigned_project_ids=frozenset({uuid.UUID(pid)}),
    )
    committed = commit_start(
        _runtime(world), user, uuid.UUID(pid), key("op-pip06"), "corr-pip06", True
    )
    fake = FakeTemporal()
    fake.started[f"pipeline-{pid}"] = (
        committed.pipeline_input
    )  # Temporal started it; the process died before the mirror write
    mirror.configure(_owner_sessions(world))
    assert (
        scalar(
            world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (committed.pending.id,)
        )
        == 0
    )
    asyncio.run(mirror.start_orphans(as_temporal_client(fake), older_than=timedelta(0)))
    assert (
        scalar(
            world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (committed.pending.id,)
        )
        == 1
    )
    assert (
        fake.started[f"pipeline-{pid}"] is committed.pipeline_input
    )  # linked, never started a second time
    asyncio.run(
        mirror.start_orphans(as_temporal_client(fake), older_than=timedelta(0))
    )  # idempotent
    assert (
        scalar(
            world, "SELECT count(*) FROM sbam.temporal_runs WHERE id=%s", (committed.pending.id,)
        )
        == 1
    )


def test_pip07_unassigned_or_revoked_callers_commit_nothing_and_start_nothing(world: World) -> None:
    fake = FakeTemporal()
    world.gated_app.state.temporal = fake
    fde, pid = seed_fde_project(world, "Pip07a", assigned=False)
    _seed_document(world, pid)
    token = fde_token(world, fde, "pip07a")
    enroll(world, token, "/projects")
    with joined(world):
        k = key("op-pip07a")
        assert _start(world, token, pid, k).status_code == 404
    assert scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid,)) != "INGESTING"
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE project_id=%s", (pid,)) == 0
    assert_no_command_evidence(world, "pipeline_start", k)

    fde, pid, token = _setup(world, "Pip07b")
    revoke_all(world, token)
    with joined(world):
        k = key("op-pip07b")
        assert _start(world, token, pid, k).status_code in {401, 404}
    assert scalar(world, "SELECT state FROM sbam.projects WHERE id=%s", (pid,)) != "INGESTING"
    assert scalar(world, "SELECT count(*) FROM sbam.temporal_runs WHERE project_id=%s", (pid,)) == 0
    assert_no_command_evidence(world, "pipeline_start", k)
    assert fake.started == {}  # no workflow was started for either


def test_pip08_a_committed_start_mints_the_run_grant_and_root_lineage_atomically(
    world: World,
) -> None:
    _fde, pid, token = _setup(world, "Pip08")
    world.gated_app.state.temporal = FakeTemporal()
    with joined(world):
        res = _start(world, token, pid, key("op-pip08"))
        assert res.status_code == 202, res.text
    run_id = res.json()["run"]["id"]
    assert (
        scalar(
            world,
            "SELECT authority_class FROM sbam.job_run_grants WHERE temporal_run_id=%s AND temporal_workflow_id=%s",
            (run_id, f"pipeline-{pid}"),
        )
        == "USER_ATTRIBUTED"
    )
    assert (
        scalar(
            world,
            "SELECT l.operation_scope FROM sbam.job_run_lineage l WHERE l.run_id=%s AND l.state='BOUND' AND l.parent_workflow_id IS NULL",
            (run_id,),
        )
        == "pipeline"
    )
    # a start that is refused commits no grant (unassigned caller)
    fde2, pid2 = seed_fde_project(world, "Pip08b", assigned=False)
    _seed_document(world, pid2)
    t2 = fde_token(world, fde2, "pip08b")
    enroll(world, t2, "/projects")
    with joined(world):
        assert _start(world, t2, pid2, key("op-pip08b")).status_code == 404
    assert (
        scalar(world, "SELECT count(*) FROM sbam.job_run_grants WHERE project_id=%s", (pid2,)) == 0
    )
