# ruff: noqa: S106, S608, E501, RUF100, RUF059, F811, F401
"""`SqlDatasetStore._write` (test/testgen.py) under Bar 2, on real PostgreSQL: a revoked / unregistered
run writes nothing (0 `test_datasets` rows); an authorized run writes the dataset once and a retry
(`fenced_rerun`, idempotent by its own content sha256) replays by reading back the committed row
rather than inserting a second one."""

import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sbam_api.core.ids import uuid7
from sbam_api.isatvon.models import MacroSkill, SubSkill
from sbam_api.storage.local import LocalDiskBackend
from sbam_api.workflows.models import Workflow
from sbam_contracts.build import BuildStageInput
from sbam_workers import fenced
from sbam_workers.test import testgen as testgen_mod
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from temporalio.exceptions import ApplicationError
from test_central_authority_postgres import A, World, w
from test_create_workflow_fenced_postgres import _seeded_sow_version
from test_job_command_postgres import rig  # noqa: F401
from test_pipeline_state_fenced_postgres import _tree_for

pytest_plugins = ("test_project_tenant_root_postgres",)


def _sub_skill(seed: sessionmaker[Session], project: uuid.UUID) -> uuid.UUID:
    """The FK chain `test_datasets.sub_skill_id -> sub_skills -> (workflows, macro_skills)`, all real
    on PostgreSQL. `cases=[]` in every call below means `CaseRow` (its own, deeper chain) is never
    needed: `_write`'s loop over `cases` is a no-op, so this tests the Bar-2 gate on the dataset
    insert itself, not the ISATVON domain around it."""
    version, _ = _seeded_sow_version(seed, project)
    with seed() as s:
        wf = Workflow(
            id=uuid7(), tenant_id=A, project_id=project, sow_version_id=version, major=1,
            version="1.0.0", name="WF",
        )  # fmt: skip
        wf.state = "CREATED"
        s.add(wf)
        s.flush()
        macro = MacroSkill(
            id=uuid7(), tenant_id=A, project_id=project, workflow_id=wf.id, sow_version_id=version,
            macro_category="MS01_Test", name="Test", description="d", order=1, sow_refs=[],
        )  # fmt: skip
        macro.state = "PENDING"
        s.add(macro)
        s.flush()
        sub = SubSkill(
            id=uuid7(), tenant_id=A, project_id=project, workflow_id=wf.id, macro_skill_id=macro.id,
            skill_id="MS01.1_Test", skill_name="Test", order=1, isatvon={}, sow_refs=[],
            content_sha256="a" * 64,
        )  # fmt: skip
        sub.state = "VALID"
        s.add(sub)
        s.commit()
        return sub.id


@pytest.fixture
def pool(rig: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    w, checkout, project = rig
    monkeypatch.setattr(testgen_mod, "RoutedSessions", type(checkout))
    monkeypatch.setattr(fenced, "RoutedSessions", type(checkout))
    holder = {"wf": ""}
    monkeypatch.setattr(fenced.activity, "info", lambda: SimpleNamespace(workflow_id=holder["wf"]))
    engine = create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    seed = sessionmaker(engine, expire_on_commit=False)
    store = testgen_mod.SqlDatasetStore(checkout, LocalDiskBackend(tmp_path))
    yield w, checkout, project, holder, seed, store
    engine.dispose()


def _inp(
    project: uuid.UUID, workflow_id: uuid.UUID, sub_skill: uuid.UUID, run: str
) -> BuildStageInput:
    # BuildStageInput.run_id is required (RunInput base): always a real str here, never None (see
    # tg02's comment on why there is no "missing identity" case for this contract).
    return BuildStageInput(
        tenant_id=A, project_id=project, workflow_id=workflow_id,
        run_id=uuid.uuid5(uuid.NAMESPACE_OID, run),
        correlation_id="c-tg", sub_skill_id=sub_skill, build_no=1,
    )  # fmt: skip


def _datasets(seed: sessionmaker[Session], sub_skill: uuid.UUID) -> int:
    with seed() as s:
        return int(
            s.execute(
                text("SELECT count(*) FROM sbam.test_datasets WHERE sub_skill_id=:s"),
                {"s": sub_skill},
            ).scalar_one()
        )


def test_tg01_an_authorized_run_writes_once_and_a_retry_is_a_replay(pool: Any) -> None:
    w, checkout, project, holder, seed, store = pool
    wf, run = _tree_for(w, project, "tg01")
    holder["wf"] = wf
    sub_skill = _sub_skill(seed, project)
    inp = _inp(project, uuid7(), sub_skill, run)
    did = store._write(inp, [], [], [], None, False)
    assert _datasets(seed, sub_skill) == 1
    again = store._write(inp, [], [], [], None, False)  # a retry: fenced_rerun replays, same answer
    assert again == did and _datasets(seed, sub_skill) == 1


def test_tg02_revoked_and_unregistered_runs_write_nothing(pool: Any) -> None:
    # BuildStageInput.run_id is required (RunInput base): no "missing identity" case to construct.
    w, checkout, project, holder, seed, store = pool
    wf, run = _tree_for(w, project, "tg02")
    holder["wf"] = wf
    sub_skill = _sub_skill(seed, project)
    with pytest.raises(ApplicationError, match="no longer authorized"):
        store._write(_inp(project, uuid7(), sub_skill, "run-not-a-grant"), [], [], [], None, False)
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')",
            (project, wf, str(uuid.uuid5(uuid.NAMESPACE_OID, run))),
        )
    with pytest.raises(ApplicationError, match="no longer authorized"):
        store._write(_inp(project, uuid7(), sub_skill, run), [], [], [], None, False)
    assert _datasets(seed, sub_skill) == 0


def test_tg03_a_project_archived_mid_run_stops_the_write(pool: Any) -> None:
    w, checkout, project, holder, seed, store = pool
    wf, run = _tree_for(w, project, "tg03")
    holder["wf"] = wf
    sub_skill = _sub_skill(seed, project)
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (project,))
    with pytest.raises(ApplicationError, match="no longer authorized"):
        store._write(_inp(project, uuid7(), sub_skill, run), [], [], [], None, False)
    assert _datasets(seed, sub_skill) == 0
