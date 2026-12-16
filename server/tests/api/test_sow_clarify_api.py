"""GET P/sow/clarifications through the real app and auth chain. The Temporal client is a fake whose
workflow result is the questions (or hangs, fails, or is down); the model call itself is covered in
test_sow_clarify.py / test_sow_clarify_activity.py."""

import asyncio
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sbam_api.knowledge.models import KnowledgeVersion
from sbam_api.sow import clarify
from sbam_contracts.sow_clarify import ClarificationQuestions, ClarifyQuestion
from sqlalchemy import update
from temporalio.client import WorkflowFailureError
from temporalio.service import RPCError, RPCStatusCode
from test_auth import ADMIN_A, FDE_A2, TENANT_B, problem
from test_sow_api import Harness as SowHarness

QUESTION = ClarifyQuestion(
    id="Q1",
    question="What margin is applied on the costed BOM?",
    why="The quote feature needs the margin",
    section="features",
    blocking=True,
)


class Handle:
    def __init__(self, client: "Fake") -> None:
        self.client = client

    async def result(self) -> ClarificationQuestions:
        if self.client.mode == "hang":
            await asyncio.sleep(30)
        if self.client.mode == "fail":
            raise WorkflowFailureError(cause=RuntimeError("boom"))
        return ClarificationQuestions(questions=self.client.questions)


class Fake:
    def __init__(self) -> None:
        self.mode = "run"
        self.questions = [QUESTION]
        self.calls: list[dict[str, Any]] = []

    async def start_workflow(self, workflow: str, arg: Any, **kwargs: Any) -> Handle:
        if self.mode == "down":
            raise RPCError("connection refused", RPCStatusCode.UNAVAILABLE, b"")
        self.calls.append({"workflow": workflow, "arg": arg, **kwargs})
        return Handle(self)


class Harness(SowHarness):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        self.fake_temporal = Fake()
        self.client.app.state.temporal = self.fake_temporal  # type: ignore[attr-defined]

    def ask(self, token: str | None = None) -> Any:
        return self.call("GET", f"/projects/{self.project}/sow/clarifications", token or self.fde())


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def test_q01_the_fde_gets_the_questions_and_the_workflow_is_the_joinable_one(h: Harness) -> None:
    res = h.ask()
    assert res.status_code == 200, res.text
    assert [q["id"] for q in res.json()["questions"]] == ["Q1"]
    [call] = h.fake_temporal.calls
    assert call["workflow"] == "SowClarify" and call["task_queue"] == "sbam-llm"
    assert call["id"] == f"sow-clarify-{h.kv}"
    assert call["id_conflict_policy"].name == "USE_EXISTING"
    assert call["arg"].ref_id == h.kv and str(call["arg"].project_id) == h.project


def test_q02_no_questions_is_a_valid_answer(h: Harness) -> None:
    h.fake_temporal.questions = []
    res = h.ask()
    assert res.status_code == 200 and res.json() == {"questions": []}


def test_q03_a_slow_model_call_is_503_with_retry_after(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(clarify, "CLARIFY_WAIT_SECONDS", 0.05)
    h.fake_temporal.mode = "hang"
    res = h.ask()
    body = problem(res, 503, "CLARIFY_TIMEOUT")
    assert body["code"] == "CLARIFY_TIMEOUT" and res.headers["retry-after"] == "30"


def test_q04_a_failed_workflow_is_the_same_retryable_503(h: Harness) -> None:
    h.fake_temporal.mode = "fail"
    problem(h.ask(), 503, "CLARIFY_TIMEOUT")


def test_q05_temporal_down_is_503_and_not_the_timeout_code(h: Harness) -> None:
    h.fake_temporal.mode = "down"
    res = h.ask()
    assert res.status_code == 503 and res.json()["code"] != "CLARIFY_TIMEOUT"


def test_q06_without_a_ready_knowledge_version_it_is_409_and_asks_nothing(h: Harness) -> None:
    with h.sessions() as s:
        s.execute(update(KnowledgeVersion).values(state="BUILDING"))
        s.commit()
    problem(h.ask(), 409, "KNOWLEDGE_NOT_READY")
    assert h.fake_temporal.calls == []


def test_q07_other_tenant_and_unassigned_fde_get_404_and_ask_nothing(h: Harness) -> None:
    other = h.realm.token(uuid.uuid4(), tenant_id=[str(TENANT_B)])
    for token in (other, h.realm.token(FDE_A2)):
        problem(h.ask(token), 404, "NOT_FOUND")
    assert h.fake_temporal.calls == []


def test_q08_an_admin_cannot_ask(h: Harness) -> None:
    admin = h.ask(h.realm.token(ADMIN_A, realm_access={"roles": ["sbam-admin"]}))
    assert admin.status_code in (403, 404)
    assert h.fake_temporal.calls == []
