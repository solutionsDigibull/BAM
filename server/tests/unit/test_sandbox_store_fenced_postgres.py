# ruff: noqa: S106, S608, E501, RUF100, RUF059, F811, F401
"""`SqlRunStore.claim` (sandbox/store.py) under Bar 2, on real PostgreSQL: a revoked or unregistered
run writes nothing (0 `sandbox_runs` rows); an authorized run claims a row once and a retry is a
genuine Bar-2 replay (no second INSERT).

Part of the big-3 unfenced-writer fix proof (commit/activities.py, sandbox/store.py,
staging/runtime.py; fixed at 3fba3bc2). Covers `claim`, the most representative of this file's 3
gated writers (`claim`, `record_vm`, `finish`): unlike the other two it needs no pre-existing
`sandbox_runs` row, so it is the only one of the three that is self-contained once the
code_attempt/dataset lineage exists.

`BuildStageInput.run_id` (via `WorkflowRef(RunInput)`) is a mandatory `UUID`, not `UUID | None`
(unlike `WorkflowCommitInput`/`NotifyRequest`), so the "run identity missing" branch of `_fenced`
cannot be reached through this contract's own validation - not tested here for that reason, not an
oversight.
"""

import uuid
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sbam_api.builds.models import CodeAttempt
from sbam_api.core.ids import uuid7
from sbam_api.isatvon.models import MacroSkill, SubSkill
from sbam_api.storage.base import StorageBackend
from sbam_api.testgen.models import DatasetRow
from sbam_api.workflows.models import Workflow
from sbam_contracts.build import BuildStageInput
from sbam_contracts.sandbox import SandboxMode
from sbam_workers import fenced
from sbam_workers.sandbox import store
from sbam_workers.sandbox.load import Identity
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from temporalio.exceptions import ApplicationError
from test_central_authority_postgres import A, World, w
from test_create_workflow_fenced_postgres import _seeded_sow_version
from test_job_command_postgres import rig  # noqa: F401
from test_pipeline_state_fenced_postgres import _tree_for

pytest_plugins = ("test_project_tenant_root_postgres",)


def _sub_skill(seed: sessionmaker[Session], project: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """A real Workflow -> MacroSkill -> SubSkill lineage (0090's composite FKs want it)."""
    version, _ = _seeded_sow_version(seed, project)
    with seed() as s:
        wf = Workflow(
            id=uuid7(), tenant_id=A, project_id=project, sow_version_id=version,
            major=1, version="1.0.0", name="WF",
        )  # fmt: skip
        wf.state = "CREATED"
        s.add(wf)
        s.flush()
        macro = MacroSkill(
            id=uuid7(), tenant_id=A, project_id=project, workflow_id=wf.id,
            sow_version_id=version, macro_category="MS01_Test", name="Test",
            description="d", order=1, sow_refs=[],
        )  # fmt: skip
        macro.state = "PENDING"
        s.add(macro)
        s.flush()
        sub = SubSkill(
            id=uuid7(), tenant_id=A, project_id=project, workflow_id=wf.id,
            macro_skill_id=macro.id, skill_id="MS01.1_Test", skill_name="Test",
            order=1, isatvon={}, sow_refs=[], content_sha256="a" * 64,
        )  # fmt: skip
        sub.state = "VALID"
        s.add(sub)
        s.commit()
        return wf.id, sub.id


def _code_attempt(
    seed: sessionmaker[Session], project: uuid.UUID, workflow_id: uuid.UUID, sub_skill_id: uuid.UUID
) -> uuid.UUID:
    with seed() as s:
        ca = CodeAttempt(
            id=uuid7(), tenant_id=A, project_id=project, workflow_id=workflow_id,
            sub_skill_id=sub_skill_id, build_no=1, cycle=0, attempt=0,
            template_name="t", template_version="1", template_sha256="a" * 64,
            status="BODIES_GENERATED", bodies={}, trace_id="trace-1",
        )  # fmt: skip
        s.add(ca)
        s.commit()
        return ca.id


def _dataset(seed: sessionmaker[Session], project: uuid.UUID, sub_skill_id: uuid.UUID) -> uuid.UUID:
    with seed() as s:
        d = DatasetRow(
            id=uuid7(), tenant_id=A, project_id=project, sub_skill_id=sub_skill_id,
            version=1, files_keys=[], mocks_keys=[], sha256="b" * 64,
        )  # fmt: skip
        s.add(d)
        s.commit()
        return d.id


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
        yield w, checkout, project, holder, run_store, code_attempt_id, dataset_id
    finally:
        engine.dispose()


def _inp(project: uuid.UUID, run: str | None) -> BuildStageInput:
    return BuildStageInput(
        tenant_id=A,
        project_id=project,
        workflow_id=uuid.uuid4(),  # not the fencing identity - that's the temporal `workflow_id` kw
        run_id=uuid.uuid5(uuid.NAMESPACE_OID, run) if run else uuid.uuid4(),
        correlation_id="c-" + (run or "none"),
        sub_skill_id=uuid.uuid4(),  # unrelated to the real sub_skill: claim doesn't validate it
        build_no=1,
    )


def _claimed_count(w: World, code_attempt_id: uuid.UUID, dataset_id: uuid.UUID) -> int:
    with w.root() as c:
        return int(
            c.execute(
                "SELECT count(*) FROM sbam.sandbox_runs WHERE code_attempt_id=%s AND dataset_id=%s",
                (code_attempt_id, dataset_id),
            ).fetchone()[0]
        )


def test_ss01_an_authorized_run_claims_once_and_a_retry_is_a_replay(pool: Any) -> None:
    w, checkout, project, holder, run_store, code_attempt_id, dataset_id = pool
    wf, run = _tree_for(w, project, "ss01")
    holder["wf"] = wf
    identity = Identity(
        attempt_id=code_attempt_id, dataset_id=dataset_id, runtime_digest="sha256:" + "c" * 64
    )
    claimed = run_store.claim(
        _inp(project, run), identity, SandboxMode.LOCAL_DOCKER_NONCERT,
        workflow_id=wf, activity_id="a1", activity_attempt=1,
    )  # fmt: skip
    assert claimed.replay is False and _claimed_count(w, code_attempt_id, dataset_id) == 1
    again = run_store.claim(
        _inp(project, run), identity, SandboxMode.LOCAL_DOCKER_NONCERT,
        workflow_id=wf, activity_id="a1", activity_attempt=1,
    )  # fmt: skip
    assert (
        again.replay is True and _claimed_count(w, code_attempt_id, dataset_id) == 1
    )  # no 2nd INSERT


def test_ss02_revoked_and_unregistered_runs_write_nothing(pool: Any) -> None:
    w, checkout, project, holder, run_store, code_attempt_id, dataset_id = pool
    wf, run = _tree_for(w, project, "ss02")
    holder["wf"] = wf
    identity = Identity(
        attempt_id=code_attempt_id, dataset_id=dataset_id, runtime_digest="sha256:" + "c" * 64
    )
    with pytest.raises(ApplicationError, match="no longer authorized"):
        run_store.claim(
            _inp(project, "run-not-a-grant"), identity, SandboxMode.LOCAL_DOCKER_NONCERT,
            workflow_id=wf, activity_id="a2", activity_attempt=1,
        )  # fmt: skip
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')",
            (project, wf, str(uuid.uuid5(uuid.NAMESPACE_OID, run))),
        )
    with pytest.raises(ApplicationError, match="no longer authorized"):
        run_store.claim(
            _inp(project, run), identity, SandboxMode.LOCAL_DOCKER_NONCERT,
            workflow_id=wf, activity_id="a3", activity_attempt=1,
        )  # fmt: skip
    assert _claimed_count(w, code_attempt_id, dataset_id) == 0
