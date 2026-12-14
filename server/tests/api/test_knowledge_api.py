"""E5.2 POST /projects/{project_id}/knowledge/rebuild through the real app and auth chain."""

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from a12c_support import count_sessions, opened_by
from sbam_api.core.ids import uuid7
from sbam_api.knowledge.models import KnowledgeSource, KnowledgeVersion
from sbam_api.projects.models import Project
from sqlalchemy import select, update
from test_auth import FDE_A1, FDE_A2, TENANT_A, TENANT_B, problem
from test_project_workspace import Harness as WorkspaceHarness


class Harness(WorkspaceHarness):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        bind = self.sessions.kw["bind"]
        for table in (KnowledgeVersion, KnowledgeSource):
            table.__table__.create(bind, checkfirst=True)  # type: ignore[attr-defined]

    def rebuild(self, token: str | None = None, **headers: str) -> Any:
        return self.call(
            "POST",
            f"/projects/{self.project}/knowledge/rebuild",
            token or self.fde(),
            headers=headers,
        )

    def cancel(self, kv_id: uuid.UUID, token: str | None = None, **headers: str) -> Any:
        return self.call(
            "POST",
            f"/projects/{self.project}/knowledge/{kv_id}/cancel",
            token or self.fde(),
            headers=headers,
        )

    def cancel_request(self, kv_id: uuid.UUID) -> tuple[Any, Any]:
        with self.sessions() as s:
            row = s.get(KnowledgeVersion, kv_id)
            assert row is not None
            return row.cancel_requested_at, row.cancel_requested_by

    def add_version(self, number: int, state: str) -> uuid.UUID:
        with self.sessions() as s:
            row = KnowledgeVersion(
                id=uuid7(),
                tenant_id=TENANT_A,
                project_id=uuid.UUID(self.project),
                version=number,
                run_id=uuid7(),
                cognee_dataset=f"sbam_{TENANT_A}_{self.project}",
                coverage={},
                state=state,
            )
            s.add(row)
            s.commit()
            return row.id

    def knowledge_versions(self) -> list[tuple[int, str, uuid.UUID]]:
        with self.sessions() as s:
            rows = s.scalars(select(KnowledgeVersion).order_by(KnowledgeVersion.version))
            return [(r.version, r.state, r.run_id) for r in rows]

    def set_pipeline_state(self, state: str) -> None:
        with self.sessions() as s:
            s.execute(
                update(Project).where(Project.id == uuid.UUID(self.project)).values(state=state)
            )
            s.commit()


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def test_e5_2_t06_rebuild_is_202_and_allocates_the_next_version(h: Harness) -> None:
    h.add_version(1, "READY")
    res = h.rebuild()
    assert res.status_code == 202
    run = res.json()["run"]
    assert run["type"] == "KnowledgeRebuild"
    assert run["temporal_workflow_id"] == f"knowledge-{h.project}"
    call = h.temporal.calls[0]
    assert call["task_queue"] == "sbam-knowledge" and call["id_conflict_policy"].name == "FAIL"
    assert call["arg"].project_id == uuid.UUID(h.project)
    v1, v2 = h.knowledge_versions()
    assert v1[:2] == (1, "READY")  # stays usable until v2 is READY
    assert v2[:2] == (2, "BUILDING") and str(v2[2]) == run["id"]
    assert [a.action for a in h.trail("project", "KNOWLEDGE_REBUILD_STARTED")] == [
        "KNOWLEDGE_REBUILD_STARTED"
    ]


def test_e5_2_t05_rebuild_while_building_is_409(h: Harness) -> None:
    h.add_version(1, "READY")
    h.add_version(2, "BUILDING")
    problem(h.rebuild(), 409, "KNOWLEDGE_BUILDING")
    assert len(h.knowledge_versions()) == 2 and h.temporal.calls == []


@pytest.mark.parametrize("state", ["INGESTING", "KNOWLEDGE_BUILDING"])
def test_e5_2_rebuild_while_the_pipeline_builds_is_409(h: Harness, state: str) -> None:
    h.set_pipeline_state(state)
    problem(h.rebuild(), 409, "KNOWLEDGE_BUILDING")
    assert h.knowledge_versions() == [] and h.temporal.calls == []


def test_e5_2_t07_other_tenant_and_unassigned_fde_get_404(h: Harness) -> None:
    other_tenant = h.realm.token(uuid.uuid4(), tenant_id=[str(TENANT_B)])
    problem(h.rebuild(token=other_tenant), 404, "NOT_FOUND")
    problem(h.rebuild(token=h.realm.token(FDE_A2)), 404, "NOT_FOUND")
    assert h.temporal.calls == [] and h.knowledge_versions() == []


def test_e5_2_repeated_idempotency_key_answers_the_same_run(h: Harness) -> None:
    first = h.rebuild(**{"Idempotency-Key": "k-1"})
    second = h.rebuild(**{"Idempotency-Key": "k-1"})
    assert first.status_code == second.status_code == 202
    assert first.json()["run"]["id"] == second.json()["run"]["id"]
    assert len(h.knowledge_versions()) == 1 and len(h.temporal.calls) == 1


def test_e5_2_temporal_down_is_503_and_no_version(h: Harness) -> None:
    h.temporal.down = True
    problem(h.rebuild(), 503, "TEMPORAL_UNAVAILABLE")
    assert h.knowledge_versions() == []


# --- #670 (A-12c): the route uses the request's session, and A-04 still holds --------------------


def test_a12c_t01_a_rebuild_uses_the_request_session_and_the_project_lock_session(
    h: Harness,
) -> None:
    h.add_version(1, "READY")
    assert h.rebuild(**{"Idempotency-Key": "k0"}).status_code == 202  # creates the users row
    h.set_pipeline_state("IDLE")  # the rebuild above left a BUILDING version: end it
    h.temporal.executions.clear()  # and its workflow
    with h.sessions() as s:
        s.execute(update(KnowledgeVersion).values(state="READY"))
        s.commit()
    count_sessions(h)
    opened, res = opened_by(lambda: h.rebuild(**{"Idempotency-Key": "k1"}))
    assert res.status_code == 202, res.text
    # The request's session (auth, guard, the run mirror) and the session that holds the project
    # row lock from the checks to the commit; that one stays separate on purpose (as in pipeline).
    assert opened == 2


def test_a12c_t02_an_unassigned_fde_is_refused_on_the_very_next_request(h: Harness) -> None:
    assert h.rebuild().status_code == 202
    h.members.assigned[FDE_A1] = set()
    problem(h.rebuild(), 404, "NOT_FOUND")


# --- #1199: POST P/knowledge/{kv_id}/cancel -------------------------------------------------------


def test_1199_stop_t03_other_tenant_404(h: Harness) -> None:
    kv = h.add_version(1, "BUILDING")
    other_tenant = h.realm.token(uuid.uuid4(), tenant_id=[str(TENANT_B)])
    problem(h.cancel(kv, token=other_tenant), 404, "NOT_FOUND")
    assert h.cancel_request(kv) == (None, None)


def test_1199_stop_t03_unassigned_fde_404(h: Harness) -> None:
    kv = h.add_version(1, "BUILDING")
    problem(h.cancel(kv, token=h.realm.token(FDE_A2)), 404, "NOT_FOUND")
    problem(h.cancel(uuid.uuid4()), 404, "NOT_FOUND")  # an unknown version, too
    assert h.cancel_request(kv) == (None, None)


@pytest.mark.parametrize("state", ["READY", "FAILED"])
def test_1199_stop_t02_cancel_finished_build_409(h: Harness, state: str) -> None:
    kv = h.add_version(1, state)
    body = problem(h.cancel(kv), 409, "INVALID_TRANSITION")
    assert f"status {state}" in body["detail"]
    assert h.cancel_request(kv) == (None, None)
    assert h.trail("project", "KNOWLEDGE_CANCEL_REQUESTED") == []


def test_1199_cancel_building_202_sets_request_and_audits(h: Harness) -> None:
    kv = h.add_version(1, "BUILDING")
    res = h.cancel(kv)
    assert res.status_code == 202, res.text
    assert (res.json()["id"], res.json()["status"]) == (str(kv), "BUILDING")  # the worker ends it
    at, by = h.cancel_request(kv)
    assert at is not None and by is not None
    [audit] = h.trail("project", "KNOWLEDGE_CANCEL_REQUESTED")
    assert audit.after == {"knowledge_version_id": str(kv), "knowledge_version": 1}


def test_1199_cancel_idempotency_key_replays(h: Harness) -> None:
    kv = h.add_version(1, "BUILDING")
    first = h.cancel(kv, **{"Idempotency-Key": "c-1"})
    with h.sessions() as s:  # the build has ended since: the replay still answers 202
        s.execute(update(KnowledgeVersion).values(state="FAILED"))
        s.commit()
    second = h.cancel(kv, **{"Idempotency-Key": "c-1"})
    assert first.status_code == second.status_code == 202
    assert second.json()["status"] == "FAILED"
    assert len(h.trail("project", "KNOWLEDGE_CANCEL_REQUESTED")) == 1


def test_1199_second_cancel_is_noop_202(h: Harness) -> None:
    kv = h.add_version(1, "BUILDING")
    assert h.cancel(kv).status_code == 202
    first = h.cancel_request(kv)
    assert h.cancel(kv).status_code == 202
    assert h.cancel_request(kv) == first  # set once: the first request's time and actor stay
    assert len(h.trail("project", "KNOWLEDGE_CANCEL_REQUESTED")) == 1


# --- DIG-13: a cancel that races the build worker is never a 500 ----------------------------------


def _race_once(monkeypatch: pytest.MonkeyPatch, h: Harness, then_state: str | None) -> list[int]:
    """The first audit write fails like a stale row (the worker updated it a moment ago); optionally
    the worker also finished the build meanwhile."""
    from sbam_api.knowledge import service as knowledge_service
    from sqlalchemy.orm.exc import StaleDataError

    real, calls = knowledge_service.record, [0]  # type: ignore[attr-defined]

    def flaky(*args: object, **kwargs: object) -> object:
        calls[0] += 1
        if calls[0] == 1:
            if then_state:
                with h.sessions() as s:
                    s.execute(update(KnowledgeVersion).values(state=then_state))
                    s.commit()
            raise StaleDataError("row changed by the worker")
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(knowledge_service, "record", flaky)
    return calls


def test_dig13_a_stale_write_is_retried_and_answers_202(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    kv = h.add_version(1, "BUILDING")
    calls = _race_once(monkeypatch, h, then_state=None)
    res = h.cancel(kv)
    assert res.status_code == 202, res.text
    assert calls[0] == 2 and h.cancel_request(kv)[0] is not None
    assert len(h.trail("project", "KNOWLEDGE_CANCEL_REQUESTED")) == 1


def test_dig13_when_the_build_ended_in_the_race_the_answer_is_409_not_500(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    kv = h.add_version(1, "BUILDING")
    _race_once(monkeypatch, h, then_state="READY")
    problem(h.cancel(kv), 409, "INVALID_TRANSITION")
    assert h.trail("project", "KNOWLEDGE_CANCEL_REQUESTED") == []
