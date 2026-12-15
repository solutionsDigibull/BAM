# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""`apply_pipeline_transition` under Bar 2 (run grant, re-judged live): positive, revoked / archived / unregistered /
missing-identity negatives (0 writes), replay and a parallel race, on real PostgreSQL as a real tenant JOB login.
"""

import threading
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from job_permit import permit
from sbam_contracts.pipeline import TransitionRequest
from sbam_contracts.state_machines import Actor, MachineName
from sbam_workers import pipeline_state
from sbam_workers.pipeline_state import _fenced
from temporalio.exceptions import ApplicationError
from test_central_authority_postgres import A, World, w
from test_job_command_postgres import rig  # noqa: F401
from test_job_lineage_postgres import ROOT, _tree

pytest_plugins = ("test_project_tenant_root_postgres",)


@pytest.fixture(autouse=True)
def _info(monkeypatch: pytest.MonkeyPatch) -> Any:
    current = {"wf": ROOT}
    monkeypatch.setattr(
        pipeline_state.activity, "info", lambda: SimpleNamespace(workflow_id=current["wf"])
    )
    return current


def _req(project: uuid.UUID, run: str | None, key: str) -> TransitionRequest:
    return TransitionRequest(
        tenant_id=A, project_id=project, machine=MachineName.PROJECT_PIPELINE, entity_id=project,
        event="start_processing", actor=Actor.FDE, actor_id=str(uuid.uuid4()), correlation_id="c-" + key,
        idempotency_key=key, run_id=uuid.uuid5(uuid.NAMESPACE_OID, run) if run else None,
    )  # fmt: skip


def _state(w: World, project: uuid.UUID) -> str:
    with w.root() as c:
        return str(
            c.execute("SELECT state FROM sbam.projects WHERE id=%s", (project,)).fetchone()[0]
        )


def _tree_for(w: World, project: uuid.UUID, tag: str) -> tuple[str, str]:
    """A root grant whose run id is the uuid the request carries (the SBAM run id convention)."""
    run = str(uuid.uuid5(uuid.NAMESPACE_OID, "run-" + tag))
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.create_job_run_grant_v1(%s,%s,%s,'TENANT_DURABLE',NULL,NULL,3600,%s,%s,%s)",
            (project, f"{ROOT}-{tag}", run, *permit()),
        )
        c.execute(
            "SELECT bam_auth.create_job_root_lineage_v1(%s,%s,'pipeline')", (f"{ROOT}-{tag}", run)
        )
    return f"{ROOT}-{tag}", "run-" + tag


def test_ps01_an_authorized_run_applies_the_transition_once_and_a_retry_is_a_replay(
    rig: Any, _info: Any
) -> None:
    w, checkout, project = rig
    wf, run = _tree_for(w, project, "ps01")
    _info["wf"] = wf
    out = _fenced(
        checkout,
        _req(project, run, "k-ps01"),
        pipeline_state.entity_model(MachineName.PROJECT_PIPELINE),
    )
    assert out.applied is True and _state(w, project) != "IDLE"
    moved = _state(w, project)
    again = _fenced(
        checkout,
        _req(project, run, "k-ps01"),
        pipeline_state.entity_model(MachineName.PROJECT_PIPELINE),
    )
    assert again.applied is False and _state(w, project) == moved  # the journal slot: one effect


def test_ps02_revoked_unregistered_and_unidentified_runs_write_nothing(
    rig: Any, _info: Any
) -> None:
    w, checkout, project = rig
    model = pipeline_state.entity_model(MachineName.PROJECT_PIPELINE)
    wf, run = _tree_for(w, project, "ps02")
    _info["wf"] = wf
    # no run id at all: refused before any database access
    with pytest.raises(ApplicationError, match="run identity missing"):
        _fenced(checkout, _req(project, None, "k-ps02a"), model)
    # a run id with no grant (an unregistered identity presenting someone else's project): refused, 0 writes
    with pytest.raises(ApplicationError, match="no longer authorized"):
        _fenced(checkout, _req(project, "run-not-a-grant", "k-ps02b"), model)
    # the grant is revoked: refused, 0 writes
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')",
            (project, wf, str(uuid.uuid5(uuid.NAMESPACE_OID, run))),
        )
    with pytest.raises(ApplicationError, match="no longer authorized"):
        _fenced(checkout, _req(project, run, "k-ps02c"), model)
    assert _state(w, project) == "IDLE"


def test_ps03_a_project_archived_mid_run_stops_the_next_transition(rig: Any, _info: Any) -> None:
    w, checkout, project = rig
    model = pipeline_state.entity_model(MachineName.PROJECT_PIPELINE)
    wf, run = _tree_for(w, project, "ps03")
    _info["wf"] = wf
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (project,))
    with pytest.raises(ApplicationError, match="no longer authorized"):
        _fenced(checkout, _req(project, run, "k-ps03"), model)
    assert _state(w, project) == "IDLE"


def test_ps04_parallel_identical_activities_apply_once(rig: Any, _info: Any) -> None:
    w, checkout, project = rig
    model = pipeline_state.entity_model(MachineName.PROJECT_PIPELINE)
    wf, run = _tree_for(w, project, "ps04")
    _info["wf"] = wf
    outs: list[Any] = []

    def one() -> None:
        try:
            outs.append(_fenced(checkout, _req(project, run, "k-ps04"), model).applied)
        except Exception as exc:  # a loser may be refused/serialized, never double-apply
            outs.append(type(exc).__name__)

    threads = [threading.Thread(target=one) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(90)
    assert outs.count(True) == 1, outs
    with w.root() as c:
        assert (
            c.execute(
                "SELECT count(*) FROM sbam.audit_log WHERE correlation_id='c-k-ps04' OR idempotency_key='k-ps04'"
            ).fetchone()[0]
            >= 1
        )


def test_ps05_child_registration_bind_and_the_child_acting_under_the_parents_grant(
    rig: Any, _info: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sbam_contracts.pipeline import BindChildRequest, RegisterChildRequest

    w, checkout, project = rig
    monkeypatch.setattr(
        pipeline_state, "RoutedSessions", type(checkout)
    )  # the rig's pool stands in for RoutedSessions
    monkeypatch.setattr(pipeline_state, "sessions", lambda: checkout)
    model = pipeline_state.entity_model(MachineName.PROJECT_PIPELINE)
    parent_wf, run = _tree_for(w, project, "ps05")
    run_uuid = uuid.uuid5(uuid.NAMESPACE_OID, run)
    child_wf = "build-ps05-1"
    reg = RegisterChildRequest(
        tenant_id=A,
        parent_run_id=run_uuid,
        child_workflow_id=child_wf,
        child_run_id=run_uuid,
        scope="sub_skill_build",
    )
    # the child acts as nothing before it is registered and bound
    _info["wf"] = child_wf
    with pytest.raises(ApplicationError, match="no longer authorized"):
        _fenced(checkout, _req(project, run, "k-ps05-pre"), model)
    # a NON-member (a different workflow id) cannot register a child under this tree
    _info["wf"] = "impostor-wf"
    with pytest.raises(ApplicationError, match="not authorized"):
        pipeline_state.register_job_child(reg)
    # the parent registers; bind before registration is refused, after it binds once
    _info["wf"] = parent_wf
    pipeline_state.register_job_child(reg)
    pipeline_state.register_job_child(reg)  # idempotent (journal replay)
    _info["wf"] = child_wf
    with pytest.raises(ApplicationError, match="not authorized"):
        pipeline_state.bind_job_child(
            BindChildRequest(tenant_id=A, run_id=uuid.uuid4())
        )  # not the authorized run id
    pipeline_state.bind_job_child(BindChildRequest(tenant_id=A, run_id=run_uuid))
    out = _fenced(
        checkout, _req(project, run, "k-ps05"), model
    )  # now the child writes under the parent's grant
    assert out.applied is True
    # parent revoked: the child (and a new registration) is stopped
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')",
            (project, parent_wf, str(run_uuid)),
        )
    with pytest.raises(ApplicationError, match="no longer authorized"):
        _fenced(checkout, _req(project, run, "k-ps05-after"), model)
