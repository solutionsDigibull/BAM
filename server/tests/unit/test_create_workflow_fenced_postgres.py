# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""`create_for_approval` (workflows/create.py) under Bar 2, on real PostgreSQL: a revoked / unregistered
/ missing-identity run writes nothing (0 Workflow rows); an authorized run creates the Workflow once
and a retry (`fenced_rerun`, idempotent by the SOW version's natural key) replays by reading back the
committed row rather than inserting a second one."""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sbam_api.core.ids import uuid7
from sbam_api.knowledge.models import KnowledgeVersion
from sbam_api.sow.models import Sow, SowVersion
from sbam_api.sow.service import canonical_sha256
from sbam_workers import fenced
from sbam_workers.workflows import create as create_mod
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from temporalio.exceptions import ApplicationError
from test_central_authority_postgres import A, World, w
from test_job_command_postgres import rig  # noqa: F401
from test_pipeline_state_fenced_postgres import _tree_for
from workflows_db import STRUCTURED, create_input, workflows

pytest_plugins = ("test_project_tenant_root_postgres",)


def _seeded_sow_version(seed: sessionmaker[Session], project: uuid.UUID) -> tuple[uuid.UUID, str]:
    """An approved SOW version with a real `knowledge_versions` row behind it (`workflows_db.sow_version`
    hardcodes its own random `knowledge_version_id`, unenforced as a FK on the SQLite rig it was written
    for but a real one on PostgreSQL, so it is re-implemented here with a row that actually exists).
    """
    sha = canonical_sha256(STRUCTURED)
    with seed() as s:
        kv = KnowledgeVersion(
            tenant_id=A, project_id=project, version=1, run_id=uuid7(),
            cognee_dataset="d", coverage={}, state="READY",
        )  # fmt: skip
        s.add(kv)
        s.flush()
        sow = Sow(tenant_id=A, project_id=project)
        s.add(sow)
        s.flush()
        version = SowVersion(
            tenant_id=A, project_id=project, sow_id=sow.id, version=1, source="GENERATED",
            run_id=uuid7(), knowledge_version_id=kv.id, structured=STRUCTURED, sha256=sha,
        )  # fmt: skip
        version.state = "APPROVED"
        s.add(version)
        s.flush()
        sow.approved_version_id = version.id
        sow.current_version_id = version.id
        s.commit()
        return version.id, sha


@pytest.fixture
def pool(rig: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    w, checkout, project = rig
    # Both `create.RoutedSessions` (create_for_approval's own gate) and `fenced.RoutedSessions`
    # (the second gate inside `fenced_rerun`) must be patched, or the second silently takes the
    # unfenced dev/test path (found the hard way testing `notify` just before this file).
    monkeypatch.setattr(create_mod, "RoutedSessions", type(checkout))
    monkeypatch.setattr(fenced, "RoutedSessions", type(checkout))
    holder = {"wf": ""}
    monkeypatch.setattr(fenced.activity, "info", lambda: SimpleNamespace(workflow_id=holder["wf"]))
    # A root-privileged sessionmaker on the SAME database, for seeding the SOW version `rig`'s tenant
    # JOB login has no reason to write (the API, not a job, approves a SOW).
    engine = create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    seed = sessionmaker(engine, expire_on_commit=False)
    yield w, checkout, project, holder, seed
    engine.dispose()


def test_cw01_an_authorized_run_creates_the_workflow_once_and_a_retry_is_a_replay(
    pool: Any,
) -> None:
    w, checkout, project, holder, seed = pool
    wf, run = _tree_for(w, project, "cw01")
    holder["wf"] = wf
    run_uuid = uuid.uuid5(uuid.NAMESPACE_OID, run)
    version, sha = _seeded_sow_version(seed, project)
    inp = create_input(A, project, version, sha, run=run_uuid)
    first = create_mod.create_for_approval(checkout, inp)
    assert len(workflows(seed, project)) == 1
    again = create_mod.create_for_approval(checkout, inp)  # a retry: fenced_rerun replays
    assert again == first and len(workflows(seed, project)) == 1


def test_cw02_revoked_and_unregistered_runs_write_nothing(pool: Any) -> None:
    # CreateWorkflowInput.run_id is required (non-optional) by its contract, so, unlike NotifyRequest/
    # TransitionRequest, there is no "missing identity" case to construct here: Pydantic itself refuses
    # a None run_id before create_for_approval's own defensive check could ever see one.
    w, checkout, project, holder, seed = pool
    wf, run = _tree_for(w, project, "cw02")
    holder["wf"] = wf
    version, sha = _seeded_sow_version(seed, project)
    unregistered = uuid.uuid5(uuid.NAMESPACE_OID, "run-not-a-grant")
    with pytest.raises(ApplicationError, match="no longer authorized"):
        create_mod.create_for_approval(
            checkout, create_input(A, project, version, sha, run=unregistered)
        )
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')",
            (project, wf, str(uuid.uuid5(uuid.NAMESPACE_OID, run))),
        )
    run_uuid = uuid.uuid5(uuid.NAMESPACE_OID, run)
    with pytest.raises(ApplicationError, match="no longer authorized"):
        create_mod.create_for_approval(
            checkout, create_input(A, project, version, sha, run=run_uuid)
        )
    assert workflows(seed, project) == []


def test_cw03_a_project_archived_mid_run_stops_the_create(pool: Any) -> None:
    w, checkout, project, holder, seed = pool
    wf, run = _tree_for(w, project, "cw03")
    holder["wf"] = wf
    version, sha = _seeded_sow_version(seed, project)
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (project,))
    run_uuid = uuid.uuid5(uuid.NAMESPACE_OID, run)
    with pytest.raises(ApplicationError, match="no longer authorized"):
        create_mod.create_for_approval(
            checkout, create_input(A, project, version, sha, run=run_uuid)
        )
    assert workflows(seed, project) == []
