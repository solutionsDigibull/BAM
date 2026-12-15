"""#1487: `POST P/knowledge/{kv_id}/verify` starts `KnowledgeVerify` (202 with the run) for a
readable version; 409 KNOWLEDGE_NOT_READY otherwise; 503 when Temporal is down; 404 for another
tenant, an unassigned project or an unknown version. `GET P/knowledge/{kv_id}/verify` returns the
stored pairs.
"""

import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sbam_api.knowledge.models import KnowledgeVersion
from sbam_contracts.knowledge import KNOWLEDGE_VERIFY, knowledge_verify_workflow_id
from sbam_contracts.runs import TaskQueue
from temporalio.common import WorkflowIDConflictPolicy
from test_auth import FDE_A2, problem
from test_knowledge_api import Harness

PAIRS = [{"question": "What does Press 1 run?", "answer": "Press 1 runs Line 1."}]


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def readable(h: Harness, state: str = "READY", bundle: str | None = "okf/bundle.json") -> uuid.UUID:
    kv = h.add_version(1, state)
    with h.sessions() as s:
        row = s.get(KnowledgeVersion, kv)
        assert row is not None
        row.okf_bundle_key = bundle
        s.commit()
    return kv


def url(h: Harness, kv: uuid.UUID) -> str:
    return f"/projects/{h.project}/knowledge/{kv}/verify"


def test_1487_t01_a_ready_version_starts_verify_on_the_llm_queue(h: Harness) -> None:
    kv = readable(h)
    res = h.call("POST", url(h, kv), h.fde())
    assert res.status_code == 202, res.text
    project = uuid.UUID(h.project)
    assert res.json()["run"]["temporal_workflow_id"] == knowledge_verify_workflow_id(project)
    [call] = h.temporal.calls
    assert call["workflow"] == KNOWLEDGE_VERIFY
    assert call["task_queue"] == TaskQueue.LLM.value
    assert call["id_conflict_policy"] == WorkflowIDConflictPolicy.TERMINATE_EXISTING
    assert call["arg"].ref_id == kv
    assert str(call["arg"].project_id) == h.project


@pytest.mark.parametrize(("state", "bundle"), [("BUILDING", None), ("FAILED", None)])
def test_1487_t02_a_version_without_a_readable_bundle_is_409(
    h: Harness, state: str, bundle: str | None
) -> None:
    kv = readable(h, state, bundle)
    problem(h.call("POST", url(h, kv), h.fde()), 409, "KNOWLEDGE_NOT_READY")
    assert h.temporal.calls == []


def test_1487_t03_temporal_down_is_503(h: Harness) -> None:
    kv = readable(h)
    h.temporal.down = True
    problem(h.call("POST", url(h, kv), h.fde()), 503, "ORCHESTRATOR_UNAVAILABLE")


def test_1487_t04_unassigned_project_or_unknown_version_is_404(h: Harness) -> None:
    kv = readable(h)
    problem(h.call("POST", url(h, kv), h.realm.token(FDE_A2)), 404, "NOT_FOUND")
    problem(h.call("GET", url(h, kv), h.realm.token(FDE_A2)), 404, "NOT_FOUND")
    problem(h.call("POST", url(h, uuid.uuid4()), h.fde()), 404, "NOT_FOUND")
    problem(h.call("GET", url(h, uuid.uuid4()), h.fde()), 404, "NOT_FOUND")
    assert h.temporal.calls == []


def test_1487_t05_get_returns_none_until_asked_then_the_stored_pairs(h: Harness) -> None:
    kv = readable(h)
    res = h.call("GET", url(h, kv), h.fde())
    assert res.status_code == 200, res.text
    assert res.json()["verification"] is None and res.json()["version"] == 1
    with h.sessions() as s:
        row = s.get(KnowledgeVersion, kv)
        assert row is not None
        row.verification = {
            "state": "READY",
            "pairs": PAIRS,
            "generated_at": "2026-12-09T10:00:00Z",
        }
        s.commit()
    body = h.call("GET", url(h, kv), h.fde()).json()
    assert body["verification"]["state"] == "READY"
    assert body["verification"]["pairs"] == PAIRS


def test_1487_t06_a_malformed_stored_value_reads_as_not_asked(h: Harness) -> None:
    kv = readable(h)
    with h.sessions() as s:
        row = s.get(KnowledgeVersion, kv)
        assert row is not None
        row.verification = {"state": "SOMETHING"}
        s.commit()
    assert h.call("GET", url(h, kv), h.fde()).json()["verification"] is None
