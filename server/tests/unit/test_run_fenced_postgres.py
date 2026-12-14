# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""`run_fenced` (shared Bar-2 wrapper for worker activities) on real PostgreSQL as a tenant JOB login: positive + replay,
revoked / archived / unregistered / identity-missing / stale recovery generation => 0 writes.

rf05/rf06 cover `fenced_rerun` specifically (ISA-2: isatvon/{carry_over,macros,sub_skills,regenerate} now use it, not the
plain `run_fenced` these rf01-04 exercise): a business step that is idempotent by its own natural key must, on a replay,
read back what the first run committed rather than fabricate a new answer, and a revoked run must still refuse before
the rerun path is ever reached."""

import uuid
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sbam_api.audit.repository import find_by_key, record
from sbam_api.core import job_command
from sbam_api.identity.joined_runtime import IsolatedRecoveryFence
from sbam_workers import fenced
from sqlalchemy.orm import Session
from temporalio.exceptions import ApplicationError
from test_central_authority_postgres import A, World, w
from test_job_command_postgres import _write, _written, rig  # noqa: F401
from test_pipeline_state_fenced_postgres import _tree_for

pytest_plugins = ("test_project_tenant_root_postgres",)


@pytest.fixture
def pool(rig: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    w, checkout, project = rig
    monkeypatch.setattr(fenced, "RoutedSessions", type(checkout))
    holder = {"wf": ""}
    monkeypatch.setattr(fenced.activity, "info", lambda: SimpleNamespace(workflow_id=holder["wf"]))
    return w, checkout, project, holder


def _run(checkout: Any, run: str | None, activity: str, marker: str) -> Any:
    return fenced.run_fenced(checkout, A, run, activity, [marker], _write(marker))


def test_rf01_authorized_run_writes_once_and_a_retry_is_a_replay(pool: Any) -> None:
    w, checkout, project, holder = pool
    wf, run = _tree_for(w, project, "rf01")
    holder["wf"] = wf
    run_uuid = str(uuid.uuid5(uuid.NAMESPACE_OID, run))
    assert _run(checkout, run_uuid, "step", "rf01") == "rf01" and _written(w, "rf01") == 1
    assert (
        _run(checkout, run_uuid, "step", "rf01") is None and _written(w, "rf01") == 1
    )  # replay: no second effect


def test_rf02_revoked_archived_unregistered_and_missing_identity_write_nothing(pool: Any) -> None:
    w, checkout, project, holder = pool
    wf, run = _tree_for(w, project, "rf02")
    run_uuid = str(uuid.uuid5(uuid.NAMESPACE_OID, run))
    holder["wf"] = wf
    with pytest.raises(ApplicationError, match="identity missing"):
        _run(checkout, None, "a", "rf02-none")
    holder["wf"] = "stranger"
    with pytest.raises(ApplicationError, match="no longer authorized"):
        _run(checkout, run_uuid, "a", "rf02-stranger")
    holder["wf"] = wf
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (project,))
    with pytest.raises(ApplicationError, match="no longer authorized"):
        _run(checkout, run_uuid, "b", "rf02-archived")
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ACTIVE' WHERE id=%s", (project,))
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')", (project, wf, run_uuid)
        )
    with pytest.raises(ApplicationError, match="no longer authorized"):
        _run(checkout, run_uuid, "c", "rf02-revoked")
    assert all(
        _written(w, m) == 0 for m in ("rf02-none", "rf02-stranger", "rf02-archived", "rf02-revoked")
    )


def test_rf03_a_stale_recovery_generation_writes_nothing(pool: Any) -> None:
    w, checkout, project, holder = pool
    wf, run = _tree_for(w, project, "rf03")
    holder["wf"] = wf
    run_uuid = str(uuid.uuid5(uuid.NAMESPACE_OID, run))
    job_command.set_recovery_fence(
        IsolatedRecoveryFence(generation=2, lifetime=timedelta(seconds=25))
    )
    with pytest.raises(ApplicationError, match="no longer authorized"):
        _run(checkout, run_uuid, "a", "rf03")
    assert _written(w, "rf03") == 0


def _idempotent_write(marker: str) -> Any:
    """The shape every `fenced_rerun` business must have: it looks up its own natural key first, so
    a replay (re-run as a read, then rolled back) returns the row the first run actually committed
    instead of generating a fresh, never-persisted answer."""

    def business(session: Session) -> str:
        found = find_by_key(session, A, "t", marker, f"nat:{marker}")
        if found is not None:
            return marker  # the first run's row stands; this is a replay, nothing written again
        record(
            session,
            tenant_id=A,
            actor_id="job",
            action="JOB_TEST_RERUN",
            entity_type="t",
            entity_id=marker,
            correlation_id=marker,
            idempotency_key=f"nat:{marker}",
        )
        return marker

    return business


def _rerun(checkout: Any, run: str | None, activity: str, marker: str) -> Any:
    return fenced.fenced_rerun(checkout, A, run, activity, [marker], _idempotent_write(marker))


def _rerun_written(w: World, marker: str) -> int:
    with w.root() as c:
        return int(
            c.execute(
                "SELECT count(*) FROM sbam.audit_log WHERE action='JOB_TEST_RERUN' AND entity_id=%s",
                (marker,),
            ).fetchone()[0]
        )


def test_rf05_fenced_rerun_replays_by_reading_back_the_committed_row(pool: Any) -> None:
    w, checkout, project, holder = pool
    wf, run = _tree_for(w, project, "rf05")
    holder["wf"] = wf
    run_uuid = str(uuid.uuid5(uuid.NAMESPACE_OID, run))
    assert _rerun(checkout, run_uuid, "step", "rf05") == "rf05" and _rerun_written(w, "rf05") == 1
    # a replay of the SAME fenced activity: re-run as a read, still returns the committed answer
    assert _rerun(checkout, run_uuid, "step", "rf05") == "rf05" and _rerun_written(w, "rf05") == 1


def test_rf06_a_revoked_run_refuses_fenced_rerun_before_any_business_runs(pool: Any) -> None:
    w, checkout, project, holder = pool
    wf, run = _tree_for(w, project, "rf06")
    holder["wf"] = wf
    run_uuid = str(uuid.uuid5(uuid.NAMESPACE_OID, run))
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')", (project, wf, run_uuid)
        )
    with pytest.raises(ApplicationError, match="no longer authorized"):
        _rerun(checkout, run_uuid, "step", "rf06")
    assert _rerun_written(w, "rf06") == 0


def test_rf04_a_deployed_process_without_routing_refuses_the_unfenced_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes: list[int] = []

    def pool() -> Any:  # a plain (non-routed) sessionmaker stand-in
        raise AssertionError("no session may be opened")

    monkeypatch.setenv("SBAM_ENV", "production")
    with pytest.raises(ApplicationError, match="fence unavailable"):
        fenced.run_fenced(pool, A, "r", "a", [], lambda s: writes.append(1))
    assert writes == []
    monkeypatch.setenv("SBAM_ENV", "development")  # dev/test keep the direct path
    from contextlib import nullcontext

    assert fenced.run_fenced(lambda: nullcontext(object()), A, None, "a", [], lambda s: 7) == 7
