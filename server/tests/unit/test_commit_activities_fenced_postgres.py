# ruff: noqa: S106, S608, E501, RUF100, RUF059, F811, F401
"""`CommitSteps` (commit/activities.py) under Bar 2, on real PostgreSQL.

Part of the big-3 unfenced-writer fix proof (commit/activities.py, sandbox/store.py,
staging/runtime.py; fixed at 3fba3bc2). This file is the REFUSAL-ONLY evidence for 2 of its 4
writers (`freeze`, `_abandon`): both route a revoked/unregistered run straight through `_run` ->
`run_fenced`, whose own grant check (already proven exhaustively in test_run_fenced_postgres.py,
rf01-06) raises and refuses BEFORE `business` is ever called - so the refusal case for these two
needs no frozen/certified-manifest fixture at all: `business` (the only part of either method that
touches a real Workflow) never runs, so a workflow that does not even exist is enough.

`register` and `start_staging` do NOT have this property: both run an unconditional, UNGATED read
step before `_run` is reached (`register`'s `_container_address` -> `registry.plan` -> `_resolve`;
`start_staging`'s own `service.staging_request` -> the same `_resolve`), and `_resolve` raises
`NotRegistrable`/`not_found()` for any workflow that is not FROZEN *and* WORKFLOW-certified,
regardless of the run's authority. Isolating their refusal case from their business case is not
possible without that same frozen+certified fixture - confirmed by reading `_resolve`
(workflow_registry/service.py) and `staging_request` (workflow_commit/service.py), both of which
call it. Per the directive: this is reported as a real constraint, not quietly worked around; the
positive/authorized case AND register/start_staging's refusal case still need the full fixture,
built separately.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest
from sbam_api.certifications.models import CertificationRow
from sbam_api.core.ids import uuid7
from sbam_api.storage.base import StorageBackend
from sbam_api.workflow_commit.ports import StagingRuntime, WorkflowFreezer
from sbam_api.workflow_registry import service as registry_service
from sbam_api.workflow_registry.bifrost import BifrostRegistry, RegistryEntry
from sbam_api.workflows.models import Workflow
from sbam_contracts.api import ErrorCode
from sbam_contracts.manifest import McpServerEntry, McpToolEntry, WorkflowManifest
from sbam_contracts.workflow_commit import (
    CommitCheck,
    CommitCheckName,
    StagingStartResult,
    StagingStartStatus,
    WorkflowCommitInput,
)
from sbam_workers import fenced
from sbam_workers.commit import activities
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from temporalio.exceptions import ApplicationError
from test_central_authority_postgres import A, World, w
from test_create_workflow_fenced_postgres import _seeded_sow_version
from test_job_command_postgres import rig  # noqa: F401
from test_pipeline_state_fenced_postgres import _tree_for

pytest_plugins = ("test_project_tenant_root_postgres",)

DIGEST = "sha256:" + "a" * 64


def _steps(
    sessions: Any,
    *,
    bifrost: Callable[[], Any] | None = None,
    freezer: Any = None,
    runtime: Any = None,
) -> activities.CommitSteps:
    """Build this test's harness; unused ports are intentionally inert test doubles."""
    registry_factory = bifrost if bifrost is not None else (lambda: object())
    return activities.CommitSteps(
        sessions=sessions,
        storage=cast(StorageBackend, object()),
        bifrost=cast(Callable[[], BifrostRegistry], registry_factory),
        freezer=cast(WorkflowFreezer, freezer if freezer is not None else object()),
        runtime=cast(StagingRuntime, runtime if runtime is not None else object()),
    )


@pytest.fixture
def pool(rig: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    w, checkout, project = rig
    monkeypatch.setattr(activities, "RoutedSessions", type(checkout))
    monkeypatch.setattr(fenced, "RoutedSessions", type(checkout))
    holder = {"wf": ""}
    monkeypatch.setattr(fenced.activity, "info", lambda: SimpleNamespace(workflow_id=holder["wf"]))
    steps = _steps(checkout)
    return w, checkout, project, holder, steps


def _req(project: uuid.UUID, workflow_id: uuid.UUID, run: str | None) -> WorkflowCommitInput:
    return WorkflowCommitInput(
        tenant_id=A,
        project_id=project,
        run_id=uuid.uuid5(uuid.NAMESPACE_OID, run) if run else uuid.uuid4(),
        correlation_id="c-" + (run or "none"),
        workflow_id=workflow_id,
        manifest_hash=DIGEST,
        actor_id="tester",
    )


def _audit_count(w: World, workflow_id: uuid.UUID) -> int:
    """Any audit row at all for this (never real, never referenced elsewhere) workflow id: if
    `business` had run, something would be here (freeze's transition/seal, or `record_staging`)."""
    with w.root() as c:
        return int(
            c.execute(
                "SELECT count(*) FROM sbam.audit_log WHERE entity_type='workflow' AND entity_id=%s",
                (str(workflow_id),),
            ).fetchone()[0]
        )


def test_ca01_freeze_refuses_a_revoked_or_unregistered_run_before_any_business(pool: Any) -> None:
    w, checkout, project, holder, steps = pool
    wf, run = _tree_for(w, project, "ca01")
    holder["wf"] = wf
    workflow_id = uuid.uuid4()  # business never runs: it does not need to exist
    with pytest.raises(ApplicationError, match="no longer authorized"):
        steps.freeze(_req(project, workflow_id, "run-not-a-grant"))
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')",
            (project, wf, str(uuid.uuid5(uuid.NAMESPACE_OID, run))),
        )
    with pytest.raises(ApplicationError, match="no longer authorized"):
        steps.freeze(_req(project, workflow_id, run))
    assert _audit_count(w, workflow_id) == 0


def test_ca02_abandon_swallows_the_refusal_and_still_writes_nothing(pool: Any) -> None:
    """Unlike every other gated writer in this fix, `_abandon` catches ANY exception from `_run`
    (`except Exception: logging.warning(...)`) so the FDE sees `register`'s own refusal, not this
    best-effort cleanup's - so there is no exception to assert here, only the absence of a write."""
    w, checkout, project, holder, steps = pool
    wf, run = _tree_for(w, project, "ca02")
    holder["wf"] = wf
    workflow_id = uuid.uuid4()
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')",
            (project, wf, str(uuid.uuid5(uuid.NAMESPACE_OID, run))),
        )
    from sbam_api.core.conventions import ApiError

    error = ApiError(502, ErrorCode.SERVICE_UNAVAILABLE, "the registry refused it")
    steps._abandon(_req(project, workflow_id, run), error)  # must not raise; must not write
    assert _audit_count(w, workflow_id) == 0


# --- freeze: the positive/authorized case --------------------------------------------------
#
# `OrderedFreezer.freeze` needs `OrderedFreezer.eligible` -> `checks.evaluate` to return an
# Evaluation the gated checks (UI_BUNDLE, MCP_SERVER) pass and whose Workflow is CERTIFIED; this
# re-validates `checks.evaluate`'s OWN correctness against real data (it has its own tests - see
# `checks.py`'s docstring), so it is stubbed, same as the existing API-level precedent
# (test_workflow_commit_joined_postgres.py's `_evaluation` fixture stubs the SAME property one
# layer up, for the same reason). What is NOT stubbed is the real `OrderedFreezer` write path this
# test exists to prove: a real WorkflowManifestRow gets `is_frozen=True` and the real Workflow
# transitions to FROZEN, and only for an authorized run.


def _certified_workflow(seed: sessionmaker[Session], project: uuid.UUID) -> uuid.UUID:
    """A real Workflow (CERTIFIED) with one real, unfrozen manifest row - the only two rows
    `OrderedFreezer.freeze` touches when there are no Sub-Skills (`subs`/`attempts` both empty, so
    `freeze_children`/`freeze_files`/`freeze_sub_manifests` are all no-ops)."""
    version, _ = _seeded_sow_version(seed, project)
    with seed() as s:
        wf = Workflow(
            id=uuid7(), tenant_id=A, project_id=project, sow_version_id=version,
            major=1, version="1.0.0", name="WF", created_by="SYSTEM",
        )  # fmt: skip
        wf.state = "CERTIFIED"
        s.add(wf)
        s.flush()
        from sbam_api.manifests.models import WorkflowManifestRow

        row = WorkflowManifestRow(
            id=uuid7(), tenant_id=A, project_id=project, workflow_id=wf.id,
            build_no=1, manifest={"version": "1.0.0"}, sha256=DIGEST, is_frozen=False,
        )  # fmt: skip
        s.add(row)
        s.commit()
        return wf.id


def _freeze_evaluation(session: Any, ctx: Any, workflow_id: uuid.UUID, storage: Any) -> Any:
    from sbam_api.manifests.repository import WorkflowManifestRepository
    from sbam_api.workflow_commit import checks

    workflow = session.get(Workflow, workflow_id)
    row = WorkflowManifestRepository(session, ctx).history(workflow_id)[0]
    return checks.Evaluation(
        workflow=workflow,
        row=row,
        manifest=None,
        checks=[
            CommitCheck(name=CommitCheckName.UI_BUNDLE, passed=True),
            CommitCheck(name=CommitCheckName.MCP_SERVER, passed=True),
        ],
        blockers=[],
        # `OrderedFreezer.eligible` (unlike `StateMachineFreezer.eligible`) requires `effective` not
        # None ("there is no Workflow manifest yet"); making its hash equal the row's own takes
        # `seal`'s SIMPLE branch (just flips `is_frozen`), not the derived-certificate one.
        effective=cast(
            WorkflowManifest,
            SimpleNamespace(schema_sql=None, integrity=SimpleNamespace(content_sha256=DIGEST)),
        ),
        lineage=frozenset({DIGEST}),
    )


def _frozen(w: World, workflow_id: uuid.UUID) -> tuple[str, bool]:
    with w.root() as c:
        row = c.execute(
            "SELECT state, (SELECT is_frozen FROM sbam.workflow_manifests WHERE workflow_id=%s)"
            " FROM sbam.workflows WHERE id=%s",
            (workflow_id, workflow_id),
        ).fetchone()
        return (row[0], row[1])


def test_ca03_an_authorized_run_freezes_once_and_a_retry_is_a_replay(
    pool: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sbam_api.versioning.freezer import OrderedFreezer

    w, checkout, project, holder, _throwaway_steps = pool
    engine = create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    seed = sessionmaker(engine, expire_on_commit=False)
    try:
        workflow_id = _certified_workflow(seed, project)
        monkeypatch.setattr("sbam_api.workflow_commit.checks.evaluate", _freeze_evaluation)
        # T09 (`verify_manifests`) re-validates the stored manifest JSON is a full, schema-valid
        # WorkflowManifest - its own, separately-tested precondition (same category as
        # checks.evaluate per this file's docstring), not the write path this test exists to
        # prove. Stubbing it avoids hand-building a full nested WorkflowManifest fixture with no
        # precedent anywhere in the test suite, same call 689379 independently reached.
        monkeypatch.setattr("sbam_api.versioning.freezer.verify_manifests", lambda *a, **k: None)
        steps = _steps(checkout, freezer=OrderedFreezer())
        wf, run = _tree_for(w, project, "ca03")
        holder["wf"] = wf
        steps.freeze(_req(project, workflow_id, run))
        state, is_frozen = _frozen(w, workflow_id)
        assert state == "FROZEN" and is_frozen is True
        steps.freeze(_req(project, workflow_id, run))  # same activity id: a replay, not a 2nd write
        state2, is_frozen2 = _frozen(w, workflow_id)
        assert (state2, is_frozen2) == (state, is_frozen)
    finally:
        engine.dispose()


# --- register / start_staging: both need a FROZEN, WORKFLOW-certified manifest ------------------
#
# `registry.plan`/`_resolve` (workflow_registry/service.py) is stubbed for the same reason
# `checks.evaluate` is above: it is its own, separately-tested precondition, not what this file
# exists to prove. Building a REAL one (a full, schema-valid `WorkflowManifest` with a built MCP
# server, nested WorkflowAgent/Dag/SchemaSql/Provenance trees) has no precedent anywhere in this
# test suite (checked) and would re-test the manifest/build pipeline's own correctness, not the
# Bar-2 gate this fix is about. `RegisteredWorkflowRow.certification_id` IS a real foreign key
# though (`scoped_fk(..., "certifications")`), so the one row that FK needs is real, not stubbed.


def _registrable_workflow(
    seed: sessionmaker[Session], project: uuid.UUID
) -> tuple[uuid.UUID, uuid.UUID]:
    version, _ = _seeded_sow_version(seed, project)
    with seed() as s:
        wf = Workflow(
            id=uuid7(), tenant_id=A, project_id=project, sow_version_id=version,
            major=1, version="1.0.0", name="WF", created_by="SYSTEM",
        )  # fmt: skip
        wf.state = "FROZEN"
        s.add(wf)
        s.flush()
        cert = CertificationRow(
            id=uuid7(), tenant_id=A, project_id=project, level="WORKFLOW", subject_id=wf.id,
            content_sha256=DIGEST, evidence={}, certified_at=datetime.now(UTC),
        )  # fmt: skip
        s.add(cert)
        s.commit()
        return wf.id, cert.id


def _server() -> McpServerEntry:
    return McpServerEntry(
        name="wf_test_v1_0",
        version="1.0.0",
        image_digest=DIGEST,
        tools=[
            McpToolEntry(
                name="MS01_1__action",
                skill_id="MS01.1_Test",
                role="action",
                input_schema={},
                output_schema={},
            ),
            McpToolEntry(
                name="MS01_1__check",
                skill_id="MS01.1_Test",
                role="check",
                input_schema={},
                output_schema={},
            ),
        ],
    )


class _FakeBifrost:
    def __init__(self) -> None:
        self.disabled: list[str] = []

    def register(self, name: str, address: str) -> RegistryEntry:
        return RegistryEntry(
            id="reg-" + name, name=name, disabled=False,
            tools=("MS01_1__action", "MS01_1__check"),
        )  # fmt: skip

    def find(self, name: str) -> RegistryEntry | None:
        return None

    def disable(self, entry_id: str) -> None:
        self.disabled.append(entry_id)

    def entries(self) -> list[RegistryEntry]:
        return []


def _patch_resolve(
    monkeypatch: pytest.MonkeyPatch, workflow_id: uuid.UUID, cert_id: uuid.UUID
) -> None:
    def fake_resolve(session: Any, ctx: Any, wf_id: uuid.UUID, version: str | None) -> Any:
        return registry_service._Resolved(
            workflow=session.get(Workflow, wf_id),
            manifest_hash=DIGEST,
            certification_id=cert_id,
            manifest=cast(WorkflowManifest, SimpleNamespace(ui_bundle=None)),
            server=_server(),
        )

    monkeypatch.setattr(registry_service, "_resolve", fake_resolve)


def _registered_count(w: World, workflow_id: uuid.UUID) -> int:
    with w.root() as c:
        return int(
            c.execute(
                "SELECT count(*) FROM sbam.registered_workflows WHERE workflow_id=%s",
                (workflow_id,),
            ).fetchone()[0]
        )


def test_ca04_an_authorized_run_registers_once_and_a_retry_is_a_replay(
    pool: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, checkout, project, holder, _throwaway_steps = pool
    engine = create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    seed = sessionmaker(engine, expire_on_commit=False)
    try:
        workflow_id, cert_id = _registrable_workflow(seed, project)
        _patch_resolve(monkeypatch, workflow_id, cert_id)
        steps = _steps(checkout, bifrost=lambda: _FakeBifrost())
        wf, run = _tree_for(w, project, "ca04")
        holder["wf"] = wf
        result = steps.register(_req(project, workflow_id, run))
        assert result.id == workflow_id and _registered_count(w, workflow_id) == 1
        again = steps.register(_req(project, workflow_id, run))  # same activity id: a replay
        assert again.id == workflow_id and _registered_count(w, workflow_id) == 1
    finally:
        engine.dispose()


def test_ca05_register_refuses_a_revoked_run_before_any_business(
    pool: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, checkout, project, holder, _throwaway_steps = pool
    engine = create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    seed = sessionmaker(engine, expire_on_commit=False)
    try:
        workflow_id, cert_id = _registrable_workflow(seed, project)
        _patch_resolve(monkeypatch, workflow_id, cert_id)
        steps = _steps(checkout, bifrost=lambda: _FakeBifrost())
        wf, run = _tree_for(w, project, "ca05")
        holder["wf"] = wf
        with w.as_("a_cmd", autocommit=True) as c:
            c.execute(
                "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')",
                (project, wf, str(uuid.uuid5(uuid.NAMESPACE_OID, run))),
            )
        with pytest.raises(ApplicationError, match="no longer authorized"):
            steps.register(_req(project, workflow_id, run))
        assert _registered_count(w, workflow_id) == 0
    finally:
        engine.dispose()


def _staging_count(w: World, workflow_id: uuid.UUID) -> int:
    with w.root() as c:
        return int(
            c.execute(
                "SELECT count(*) FROM sbam.audit_log WHERE action='WORKFLOW_COMMIT_STAGING'"
                " AND entity_type='workflow' AND entity_id=%s",
                (str(workflow_id),),
            ).fetchone()[0]
        )


def test_ca06_an_authorized_run_starts_staging_once_and_a_retry_is_a_replay(
    pool: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, checkout, project, holder, _throwaway_steps = pool
    engine = create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    seed = sessionmaker(engine, expire_on_commit=False)
    try:
        workflow_id, cert_id = _registrable_workflow(seed, project)
        _patch_resolve(monkeypatch, workflow_id, cert_id)
        fake_runtime = SimpleNamespace(
            start=lambda request: StagingStartResult(status=StagingStartStatus.STARTED, detail="ok"),
        )  # fmt: skip
        steps = _steps(checkout, bifrost=lambda: _FakeBifrost(), runtime=fake_runtime)
        wf, run = _tree_for(w, project, "ca06")
        holder["wf"] = wf
        result = steps.start_staging(_req(project, workflow_id, run))
        assert (
            result.staging.status == StagingStartStatus.STARTED
            and _staging_count(w, workflow_id) == 1
        )
        again = steps.start_staging(_req(project, workflow_id, run))  # same activity id: a replay
        assert (
            again.staging.status == StagingStartStatus.STARTED
            and _staging_count(w, workflow_id) == 1
        )
    finally:
        engine.dispose()


def test_ca07_start_staging_refuses_a_revoked_run_before_any_business(
    pool: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    w, checkout, project, holder, _throwaway_steps = pool
    engine = create_engine(
        w.db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    seed = sessionmaker(engine, expire_on_commit=False)
    try:
        workflow_id, cert_id = _registrable_workflow(seed, project)
        _patch_resolve(monkeypatch, workflow_id, cert_id)
        fake_runtime = SimpleNamespace(
            start=lambda request: StagingStartResult(status=StagingStartStatus.STARTED, detail="ok"),
        )  # fmt: skip
        steps = _steps(checkout, bifrost=lambda: _FakeBifrost(), runtime=fake_runtime)
        wf, run = _tree_for(w, project, "ca07")
        holder["wf"] = wf
        with w.as_("a_cmd", autocommit=True) as c:
            c.execute(
                "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')",
                (project, wf, str(uuid.uuid5(uuid.NAMESPACE_OID, run))),
            )
        with pytest.raises(ApplicationError, match="no longer authorized"):
            steps.start_staging(_req(project, workflow_id, run))
        assert _staging_count(w, workflow_id) == 0
    finally:
        engine.dispose()
