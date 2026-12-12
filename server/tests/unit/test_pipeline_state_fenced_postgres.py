# ruff: noqa: S106, S608, E501, RUF100, F811, F401
"""`apply_pipeline_transition` under Bar 2 (run grant, re-judged live): positive, revoked / archived / unregistered /
missing-identity negatives (0 writes), replay and a parallel race, on real PostgreSQL as a real tenant JOB login."""

import threading
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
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
    monkeypatch.setattr(pipeline_state.activity, "info", lambda: SimpleNamespace(workflow_id=current["wf"]))
    return current


def _req(project: uuid.UUID, run: str | None, key: str) -> TransitionRequest:
    return TransitionRequest(
        tenant_id=A, project_id=project, machine=MachineName.PROJECT_PIPELINE, entity_id=project,
        event="start_processing", actor=Actor.FDE, actor_id=str(uuid.uuid4()), correlation_id="c-" + key,
        idempotency_key=key, run_id=uuid.uuid5(uuid.NAMESPACE_OID, run) if run else None,
    )  # fmt: skip


def _state(w: World, project: uuid.UUID) -> str:
    with w.root() as c:
        return str(c.execute("SELECT state FROM sbam.projects WHERE id=%s", (project,)).fetchone()[0])


def _tree_for(w: World, project: uuid.UUID, tag: str) -> tuple[str, str]:
    """A root grant whose run id is the uuid the request carries (the SBAM run id convention)."""
    run = str(uuid.uuid5(uuid.NAMESPACE_OID, "run-" + tag))
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.create_job_run_grant_v1(%s,%s,%s,'TENANT_DURABLE',NULL,NULL,3600)",
            (project, f"{ROOT}-{tag}", run),
        )
        c.execute("SELECT bam_auth.create_job_root_lineage_v1(%s,%s,'pipeline')", (f"{ROOT}-{tag}", run))
    return f"{ROOT}-{tag}", "run-" + tag


def test_ps01_an_authorized_run_applies_the_transition_once_and_a_retry_is_a_replay(rig: Any, _info: Any) -> None:
    w, checkout, project = rig
    wf, run = _tree_for(w, project, "ps01")
    _info["wf"] = wf
    out = _fenced(checkout, _req(project, run, "k-ps01"), pipeline_state.entity_model(MachineName.PROJECT_PIPELINE))
    assert out.applied is True and _state(w, project) != "IDLE"
    moved = _state(w, project)
    again = _fenced(checkout, _req(project, run, "k-ps01"), pipeline_state.entity_model(MachineName.PROJECT_PIPELINE))
    assert again.applied is False and _state(w, project) == moved  # the journal slot: one effect


def test_ps02_revoked_unregistered_and_unidentified_runs_write_nothing(rig: Any, _info: Any) -> None:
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
        c.execute("SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')", (project, wf, str(uuid.uuid5(uuid.NAMESPACE_OID, run))))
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
        assert c.execute("SELECT count(*) FROM sbam.audit_log WHERE correlation_id='c-k-ps04' OR idempotency_key='k-ps04'").fetchone()[0] >= 1
