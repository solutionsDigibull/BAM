# ruff: noqa: S106, S608, E501, RUF100, RUF059, F811, F401
"""`DeployerStagingRuntime._failed` (staging/runtime.py) under Bar 2, on real PostgreSQL: a revoked /
unregistered / missing-identity run writes nothing; an authorized run records the FAILED audit row
once and a retry (`run_fenced`, no `on_replay`) is a no-op replay, not a second write.

Part of the big-3 unfenced-writer fix proof (commit/activities.py, sandbox/store.py,
staging/runtime.py; 10 call sites total across the 3 files, fixed at 3fba3bc2). This file covers
`_failed`, the simplest of staging/runtime.py's 3 gated writers (`_failed`, `_start`, `_supersede`):
it is a pure audit-log write with no container/deployer side effect, so it isolates the Bar-2 gate
itself from the deploy logic `_start` would otherwise pull in.
"""

import uuid
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sbam_api.storage.base import StorageBackend
from sbam_contracts.workflow_commit import StagingStartRequest
from sbam_workers import fenced
from sbam_workers.staging import runtime
from sbam_workers.staging.deployer import ContainerDeployer
from temporalio.exceptions import ApplicationError
from test_central_authority_postgres import A, World, w
from test_job_command_postgres import rig  # noqa: F401
from test_pipeline_state_fenced_postgres import _tree_for

pytest_plugins = ("test_project_tenant_root_postgres",)

DIGEST = "sha256:" + "a" * 64
MANIFEST = "sha256:" + "b" * 64


@pytest.fixture
def pool(rig: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    w, checkout, project = rig
    # `_fenced` checks `staging.runtime`'s own `RoutedSessions` name, which then calls
    # `fenced.run_fenced`, which checks `fenced`'s OWN `RoutedSessions` a second time: both
    # bindings must be patched, or the second check silently takes the unfenced dev/test path
    # (same two-binding trap the notify test file documents for `pipeline_state`).
    monkeypatch.setattr(runtime, "RoutedSessions", type(checkout))
    monkeypatch.setattr(fenced, "RoutedSessions", type(checkout))
    holder = {"wf": ""}
    monkeypatch.setattr(fenced.activity, "info", lambda: SimpleNamespace(workflow_id=holder["wf"]))
    deploy = runtime.DeployerStagingRuntime(
        sessions=checkout,
        storage=cast(StorageBackend, object()),
        keyring=lambda: None,
        deployer=cast(ContainerDeployer, object()),
    )
    return w, checkout, project, holder, deploy


def _req(
    project: uuid.UUID, workflow_id: uuid.UUID, run: str | None, registry_name: str
) -> StagingStartRequest:
    return StagingStartRequest(
        tenant_id=A,
        project_id=project,
        workflow_id=workflow_id,
        version="1.0.0",
        registry_name=registry_name,
        image_digest=DIGEST,
        manifest_hash=MANIFEST,
        requested_by="tester",
        run_id=uuid.uuid5(uuid.NAMESPACE_OID, run) if run else None,
    )


def _failed_count(w: World, workflow_id: uuid.UUID) -> int:
    with w.root() as c:
        return int(
            c.execute(
                "SELECT count(*) FROM sbam.audit_log WHERE entity_type='workflow' AND entity_id=%s"
                " AND action='staging_deployment_failed'",
                (str(workflow_id),),
            ).fetchone()[0]
        )


def test_sr01_an_authorized_run_records_failed_once_and_a_retry_is_a_replay(pool: Any) -> None:
    w, checkout, project, holder, deploy = pool
    wf, run = _tree_for(w, project, "sr01")
    holder["wf"] = wf
    workflow_id = uuid.uuid4()
    req = _req(project, workflow_id, run, "wf_sr01_v1_0")
    out = deploy._failed(req, "boom: the deployer refused it")
    assert out.status.value == "FAILED" and _failed_count(w, workflow_id) == 1
    out2 = deploy._failed(req, "boom: the deployer refused it")  # same activity_id: a replay
    assert out2.status.value == "FAILED" and _failed_count(w, workflow_id) == 1  # no second write


def test_sr02_revoked_unregistered_and_missing_identity_runs_write_nothing(pool: Any) -> None:
    w, checkout, project, holder, deploy = pool
    wf, run = _tree_for(w, project, "sr02")
    holder["wf"] = wf
    workflow_id = uuid.uuid4()
    with pytest.raises(ApplicationError, match="run identity missing"):
        deploy._failed(_req(project, workflow_id, None, "wf_sr02a_v1_0"), "d")
    with pytest.raises(ApplicationError, match="no longer authorized"):
        deploy._failed(_req(project, workflow_id, "run-not-a-grant", "wf_sr02b_v1_0"), "d")
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')",
            (project, wf, str(uuid.uuid5(uuid.NAMESPACE_OID, run))),
        )
    with pytest.raises(ApplicationError, match="no longer authorized"):
        deploy._failed(_req(project, workflow_id, run, "wf_sr02c_v1_0"), "d")
    assert _failed_count(w, workflow_id) == 0


def test_sr03_a_project_archived_mid_run_stops_the_write(pool: Any) -> None:
    w, checkout, project, holder, deploy = pool
    wf, run = _tree_for(w, project, "sr03")
    holder["wf"] = wf
    workflow_id = uuid.uuid4()
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (project,))
    with pytest.raises(ApplicationError, match="no longer authorized"):
        deploy._failed(_req(project, workflow_id, run, "wf_sr03_v1_0"), "d")
    assert _failed_count(w, workflow_id) == 0
