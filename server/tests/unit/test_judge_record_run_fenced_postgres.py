# ruff: noqa: S106, S608, E501, RUF100, RUF059, F811, F401
"""`record_run` (test/judge.py) under Bar 2, on real PostgreSQL: an authorized run records the
`test_runs` row once and a retry of the same run is a true no-write replay (the repository's own
`sandbox_run_id` idempotency, re-read under `fenced_rerun`, not a second insert); a revoked or
unregistered run writes nothing.

Mirrors `test_sandbox_store_fenced_postgres.py`'s rig and lineage helpers (same sub_skill/
code_attempt/dataset tree, same `SqlRunStore.claim` to mint a real, authorized `sandbox_runs` row -
`test_runs.sandbox_run_id` has its own FK to it) since judging a run always follows claiming one.
"""

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sbam_api.core.ids import uuid7
from sbam_api.db.repository import TenantContext
from sbam_api.storage.base import StorageBackend
from sbam_contracts.sandbox import SandboxMode
from sbam_workers import fenced
from sbam_workers.sandbox import store
from sbam_workers.sandbox.load import Identity
from sbam_workers.test import judge
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from temporalio.exceptions import ApplicationError
from test_central_authority_postgres import A, World, w
from test_create_workflow_fenced_postgres import _seeded_sow_version
from test_job_command_postgres import rig  # noqa: F401
from test_pipeline_state_fenced_postgres import _tree_for
from test_sandbox_store_fenced_postgres import _code_attempt, _dataset, _inp, _sub_skill

pytest_plugins = ("test_project_tenant_root_postgres",)


@pytest.fixture
def pool(rig: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    w, checkout, project = rig
    monkeypatch.setattr(store, "RoutedSessions", type(checkout))
    monkeypatch.setattr(fenced, "RoutedSessions", type(checkout))
    holder = {"wf": ""}
    monkeypatch.setattr(fenced.activity, "info", lambda: SimpleNamespace(workflow_id=holder["wf"]))
    engine = create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    seed = sessionmaker(engine, expire_on_commit=False)
    workflow_id, sub_skill_id = _sub_skill(seed, project)
    code_attempt_id = _code_attempt(seed, project, workflow_id, sub_skill_id)
    dataset_id = _dataset(seed, project, sub_skill_id)
    run_store = store.SqlRunStore(
        checkout, cast(StorageBackend, object())
    )  # storage: unused by claim
    try:
        yield w, checkout, project, holder, run_store, code_attempt_id, dataset_id, sub_skill_id
    finally:
        engine.dispose()


def _claim(pool: Any, tag: str) -> tuple[uuid.UUID, uuid.UUID]:
    """Claims a real, authorized sandbox run under `tag`'s run grant: returns (run_id, sandbox_run_id)."""
    w, checkout, project, holder, run_store, code_attempt_id, dataset_id, _ = pool
    wf, run = _tree_for(w, project, tag)
    holder["wf"] = wf
    run_id = uuid.uuid5(uuid.NAMESPACE_OID, run)
    identity = Identity(
        attempt_id=code_attempt_id, dataset_id=dataset_id, runtime_digest="sha256:" + "c" * 64
    )
    claimed = run_store.claim(
        _inp(project, run), identity, SandboxMode.LOCAL_DOCKER_NONCERT,
        workflow_id=wf, activity_id=f"claim-{tag}", activity_attempt=1,
    )  # fmt: skip
    return run_id, claimed.run_id


def _values(
    sub_skill_id: uuid.UUID, code_attempt_id: uuid.UUID, sandbox_run_id: uuid.UUID
) -> dict[str, Any]:
    return {
        "sub_skill_id": sub_skill_id,
        "code_attempt_id": code_attempt_id,
        "sandbox_run_id": sandbox_run_id,
        "suite_sha256": "a" * 64,
        "state": "PASS",
        "total": 1,
        "passed": 1,
        "failed": 0,
        "non_certifying": False,
        "results": [],
        "report_key": None,
        "created_by": "test",
    }


def _run_count(w: World, sandbox_run_id: uuid.UUID) -> int:
    with w.root() as c:
        return int(
            c.execute(
                "SELECT count(*) FROM sbam.test_runs WHERE sandbox_run_id=%s", (sandbox_run_id,)
            ).fetchone()[0]
        )


def test_rr01_an_authorized_run_records_once_and_a_retry_is_a_replay(pool: Any) -> None:
    w, checkout, project, holder, run_store, code_attempt_id, dataset_id, sub_skill_id = pool
    run_id, sandbox_run_id = _claim(pool, "rr01")
    values = _values(sub_skill_id, code_attempt_id, sandbox_run_id)
    ctx = TenantContext(A, project)

    row_id = asyncio.run(judge.record_run(checkout, ctx, run_id, values))
    assert _run_count(w, sandbox_run_id) == 1

    again = asyncio.run(judge.record_run(checkout, ctx, run_id, values))
    assert again == row_id
    assert _run_count(w, sandbox_run_id) == 1  # no 2nd INSERT


def test_rr02_revoked_and_unregistered_runs_write_nothing(pool: Any) -> None:
    w, checkout, project, holder, run_store, code_attempt_id, dataset_id, sub_skill_id = pool
    run_id, sandbox_run_id = _claim(pool, "rr02")
    unregistered_values = _values(sub_skill_id, code_attempt_id, uuid7())
    ctx = TenantContext(A, project)

    unregistered_run = uuid.uuid5(uuid.NAMESPACE_OID, "rr02-not-a-grant")
    with pytest.raises(ApplicationError, match="no longer authorized"):
        asyncio.run(judge.record_run(checkout, ctx, unregistered_run, unregistered_values))
    assert _run_count(w, unregistered_values["sandbox_run_id"]) == 0

    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')",
            (project, holder["wf"], str(run_id)),
        )
    values = _values(sub_skill_id, code_attempt_id, sandbox_run_id)
    with pytest.raises(ApplicationError, match="no longer authorized"):
        asyncio.run(judge.record_run(checkout, ctx, run_id, values))
    assert _run_count(w, sandbox_run_id) == 0
