# ruff: noqa: S106, S608, E501, RUF100, RUF059, F811, F401
"""`notify` (pipeline_state.py) under Bar 2, on real PostgreSQL: a revoked / unregistered / missing-
identity run writes nothing (0 audit rows, 0 outbox rows); an authorized run notifies once and a
retry (`fenced_rerun`) replays by reading back the committed row rather than writing again.

`notify` had zero prior test coverage (unlike its sibling `apply_pipeline_transition`, ps01-05 in
`test_pipeline_state_fenced_postgres.py`, which this file does not touch), so pn01 also covers its
baseline positive-case correctness, not only the refusal case.
"""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sbam_contracts.pipeline import NotifyRequest
from sbam_workers import fenced, pipeline_state
from temporalio.exceptions import ApplicationError
from test_central_authority_postgres import A, World, w
from test_job_command_postgres import rig  # noqa: F401
from test_pipeline_state_fenced_postgres import _tree_for

pytest_plugins = ("test_project_tenant_root_postgres",)


@pytest.fixture
def pool(rig: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    w, checkout, project = rig
    # `notify` checks `pipeline_state.RoutedSessions` itself before calling `fenced_rerun`, which
    # (as `fenced.run_fenced`) checks its OWN module's `RoutedSessions` name a second time: both
    # bindings must be patched, or the second check silently takes the unfenced dev/test path.
    monkeypatch.setattr(pipeline_state, "RoutedSessions", type(checkout))
    monkeypatch.setattr(fenced, "RoutedSessions", type(checkout))
    monkeypatch.setattr(pipeline_state, "sessions", lambda: checkout)
    holder = {"wf": ""}
    monkeypatch.setattr(fenced.activity, "info", lambda: SimpleNamespace(workflow_id=holder["wf"]))
    return w, checkout, project, holder


def _req(
    project: uuid.UUID, run: str | None, key: str, entity: uuid.UUID | None = None
) -> NotifyRequest:
    return NotifyRequest(
        tenant_id=A, project_id=project, type="pipeline.reminder", entity_type="project",
        entity_id=entity or project, payload={"k": "v"}, correlation_id="c-" + key,
        idempotency_key=key, run_id=uuid.uuid5(uuid.NAMESPACE_OID, run) if run else None,
    )  # fmt: skip


def _notified(w: World, entity: uuid.UUID, key: str) -> int:
    with w.root() as c:
        return int(
            c.execute(
                "SELECT count(*) FROM sbam.audit_log WHERE entity_type='project' AND entity_id=%s"
                " AND idempotency_key=%s",
                (str(entity), key),
            ).fetchone()[0]
        )


def _outbox(w: World, key: str) -> int:
    with w.root() as c:
        return int(
            c.execute(
                "SELECT count(*) FROM sbam.notification_outbox o"
                " JOIN sbam.audit_log a ON a.id = o.audit_id WHERE a.idempotency_key=%s",
                (key,),
            ).fetchone()[0]
        )


def test_pn01_an_authorized_run_notifies_once_and_a_retry_is_a_replay(pool: Any) -> None:
    w, checkout, project, holder = pool
    wf, run = _tree_for(w, project, "pn01")
    holder["wf"] = wf
    pipeline_state.notify(_req(project, run, "k-pn01"))
    assert _notified(w, project, "k-pn01") == 1 and _outbox(w, "k-pn01") == 1
    pipeline_state.notify(
        _req(project, run, "k-pn01")
    )  # a retry: fenced_rerun replays, 0 new writes
    assert _notified(w, project, "k-pn01") == 1 and _outbox(w, "k-pn01") == 1


def test_pn02_revoked_unregistered_and_missing_identity_runs_write_nothing(pool: Any) -> None:
    w, checkout, project, holder = pool
    wf, run = _tree_for(w, project, "pn02")
    holder["wf"] = wf
    with pytest.raises(ApplicationError, match="run identity missing"):
        pipeline_state.notify(_req(project, None, "k-pn02a"))
    with pytest.raises(ApplicationError, match="no longer authorized"):
        pipeline_state.notify(_req(project, "run-not-a-grant", "k-pn02b"))
    with w.as_("a_cmd", autocommit=True) as c:
        c.execute(
            "SELECT bam_auth.revoke_job_run_v1(%s,%s,%s,'cancelled')",
            (project, wf, str(uuid.uuid5(uuid.NAMESPACE_OID, run))),
        )
    with pytest.raises(ApplicationError, match="no longer authorized"):
        pipeline_state.notify(_req(project, run, "k-pn02c"))
    assert all(_notified(w, project, k) == 0 for k in ("k-pn02a", "k-pn02b", "k-pn02c"))
    assert all(_outbox(w, k) == 0 for k in ("k-pn02a", "k-pn02b", "k-pn02c"))


def test_pn03_a_project_archived_mid_run_stops_the_notification(pool: Any) -> None:
    w, checkout, project, holder = pool
    wf, run = _tree_for(w, project, "pn03")
    holder["wf"] = wf
    with w.root() as c:
        c.execute("UPDATE sbam.projects SET status='ARCHIVED' WHERE id=%s", (project,))
    with pytest.raises(ApplicationError, match="no longer authorized"):
        pipeline_state.notify(_req(project, run, "k-pn03"))
    assert _notified(w, project, "k-pn03") == 0
