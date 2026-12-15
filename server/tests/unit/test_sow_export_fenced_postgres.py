# ruff: noqa: S106, S608, E501, RUF100, RUF059, F811, F401
"""`export_version` (sow/export/activity.py) under Bar 2, on real PostgreSQL: a revoked / unregistered
run writes nothing (0 `sow_exports` rows); an authorized run renders and records the export once and a
retry (`fenced_rerun`, idempotent by (sow_version_id, status, format, template)) replays by reading
back the committed row rather than rendering and inserting again."""

import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sbam_api.sow.models import SowExport
from sbam_api.storage.local import LocalDiskBackend
from sbam_contracts.sow_api import ExportFormat, SowExportInput
from sbam_workers import fenced
from sbam_workers.sow.export import activity as export_mod
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from temporalio.exceptions import ApplicationError
from test_central_authority_postgres import A, World, w
from test_create_workflow_fenced_postgres import _seeded_sow_version
from test_job_command_postgres import rig  # noqa: F401
from test_pipeline_state_fenced_postgres import _tree_for

pytest_plugins = ("test_project_tenant_root_postgres",)


@pytest.fixture
def pool(rig: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    w, checkout, project = rig
    monkeypatch.setattr(export_mod, "RoutedSessions", type(checkout))
    monkeypatch.setattr(fenced, "RoutedSessions", type(checkout))
    holder = {"wf": ""}
    monkeypatch.setattr(fenced.activity, "info", lambda: SimpleNamespace(workflow_id=holder["wf"]))
    engine = create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    seed = sessionmaker(engine, expire_on_commit=False)
    deps = export_mod.ExportDeps(checkout, LocalDiskBackend(tmp_path))
    yield w, checkout, project, holder, seed, deps
    engine.dispose()


def _inp(project: uuid.UUID, version: uuid.UUID, run: str) -> SowExportInput:
    # SowExportInput.run_id is required (RunInput base): always a real str here, never None (see
    # sx02's comment on why there is no "missing identity" case for this contract).
    return SowExportInput(
        tenant_id=A, project_id=project, run_id=uuid.uuid5(uuid.NAMESPACE_OID, run),
        correlation_id="c-sx", sow_version_id=version, format=ExportFormat.MD,
    )  # fmt: skip


def _exports(seed: sessionmaker[Session], version: uuid.UUID) -> int:
    with seed() as s:
        return s.query(SowExport).filter(SowExport.sow_version_id == version).count()


def test_sx01_an_authorized_run_exports_once_and_a_retry_is_a_replay(pool: Any) -> None:
    w, checkout, project, holder, seed, deps = pool
    wf, run = _tree_for(w, project, "sx01")
    holder["wf"] = wf
    version, _ = _seeded_sow_version(seed, project)
    result = export_mod.export_version(deps, _inp(project, version, run))
    assert result.size > 0 and _exports(seed, version) == 1
    again = export_mod.export_version(deps, _inp(project, version, run))  # a retry: replays
    assert again == result and _exports(seed, version) == 1


def test_sx02_revoked_and_unregistered_runs_write_nothing(pool: Any) -> None:
    # SowExportInput.run_id is required (RunInput base), so, as with CreateWorkflowInput, there is
    # no "missing identity" case: Pydantic refuses a None run_id before export_version runs at all.
    w, checkout, project, holder, seed, deps = pool
    wf, run = _tree_for(w, project, "sx02")
    holder["wf"] = wf
    version, _ = _seeded_sow_version(seed, project)
    unregistered = "run-not-a-grant"
    with pytest.raises(ApplicationError, match="no longer authorized"):
        export_mod.export_version(deps, _inp(project, version, unregistered))
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')",
            (project, wf, str(uuid.uuid5(uuid.NAMESPACE_OID, run))),
        )
    with pytest.raises(ApplicationError, match="no longer authorized"):
        export_mod.export_version(deps, _inp(project, version, run))
    assert _exports(seed, version) == 0


def test_sx03_a_project_archived_mid_run_stops_the_export(pool: Any) -> None:
    w, checkout, project, holder, seed, deps = pool
    wf, run = _tree_for(w, project, "sx03")
    holder["wf"] = wf
    version, _ = _seeded_sow_version(seed, project)
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (project,))
    with pytest.raises(ApplicationError, match="no longer authorized"):
        export_mod.export_version(deps, _inp(project, version, run))
    assert _exports(seed, version) == 0
