"""#872 (WG-30): POST W/request-change/new-version opens the next PATCH version of a frozen Workflow
from its QUEUED Request-change notes, through the real app and auth chain.

The WG-19 harness stores the note (QUEUED: no build waits for it); the Workflow, its Macro Skill and
its Sub-Skills are then frozen as #132 leaves them. A fake Temporal client has no pipeline running
and records the ProjectPipeline the route starts, so the real `restart_pipeline` and run mirror run.
"""

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from sbam_api.audit.models import AuditLog
from sbam_api.isatvon.models import MacroSkill, SubSkill
from sbam_api.versioning.models import WorkflowVersionRow
from sbam_api.workflows.models import Workflow
from sbam_contracts.pipeline import PipelineInput, PipelineStage
from sqlalchemy import select
from temporalio.service import RPCError, RPCStatusCode
from test_auth import FDE_A2, TENANT_B, problem
from test_isatvon_validate_api import sample
from test_wg19_request_change import Harness as NoteHarness

KEY = "patch-key-0001"


@dataclass
class Started:
    result_run_id: str = "run-1"
    first_execution_run_id: str = "run-1"


@dataclass
class Pipelines:
    """No pipeline is running (a finished one would answer DONE; NOT_FOUND is the same here)."""

    started: list[tuple[str, Any, str]] = field(default_factory=list)

    def get_workflow_handle(self, workflow_id: str, **_: Any) -> "Gone":
        return Gone()

    async def start_workflow(self, workflow: str, inp: Any, *, id: str, **_: Any) -> Started:
        self.started.append((workflow, inp, id))
        return Started()


class Gone:
    async def query(self, *_: Any, **__: Any) -> None:
        raise RPCError("workflow not found", RPCStatusCode.NOT_FOUND, b"")

    async def describe(self, **_: Any) -> None:
        raise RPCError("workflow not found", RPCStatusCode.NOT_FOUND, b"")


class Harness(NoteHarness):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        WorkflowVersionRow.__table__.create(self.sessions.kw["bind"], checkfirst=True)  # type: ignore[attr-defined]
        self.waiting(False)
        assert self.post().json()["note"]["status"] == "QUEUED"
        second = sample()
        second["skill_metadata"]["skill_id"] = "MS01.2_Untouched"
        self.other = self.add_sub_skill(second, order=2, state="FROZEN")
        self.freeze()
        self.pipelines = Pipelines()
        self.client.app.state.temporal = self.pipelines  # type: ignore[attr-defined]

    def freeze(self) -> None:
        with self.sessions() as s:
            for model, ident in (
                (SubSkill, self.sub),
                (MacroSkill, self.macro),
                (Workflow, self.wf),
            ):
                row: Any = s.get(model, ident)
                assert row is not None
                row.state = "FROZEN"
            s.commit()

    def open(self, key: str | None = KEY, token: str | None = None, wf: Any = None) -> Any:
        headers = {} if key is None else {"Idempotency-Key": key}
        return self.call(
            "POST", self.url("/new-version", wf=wf), token or self.fde(), headers=headers
        )

    def state_now(self, model: type[Any], ident: uuid.UUID) -> str:
        with self.sessions() as s:
            found: Any = s.get(model, ident)
            assert found is not None
            return str(found.state)

    def logged(self, action: str) -> list[AuditLog]:
        with self.sessions() as s:
            return list(s.scalars(select(AuditLog).where(AuditLog.action == action)))


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    return Harness(tmp_path)


def test_wg30_t01_a_queued_note_opens_the_next_patch_version_and_its_build(h: Harness) -> None:
    res = h.open()
    assert res.status_code == 202, res.text
    assert res.json()["run"]["type"] == "ProjectPipeline"
    # the noted Sub-Skill is reopened and sent to build; the others stay frozen (certified children)
    assert h.state_now(SubSkill, h.sub) == "BUILDING"
    assert h.state_now(SubSkill, h.other) == "FROZEN"
    assert h.state_now(MacroSkill, h.macro) == "BUILDING"
    assert h.state_now(Workflow, h.wf) == "BUILDING"
    [(workflow, inp, _)] = h.pipelines.started
    assert workflow == "ProjectPipeline" and isinstance(inp, PipelineInput)
    resume = inp.resume
    assert resume is not None and resume.stage is PipelineStage.BUILD_SCHEMA_SQL
    assert resume.workflow_id == h.wf and resume.certified == [h.other]
    assert resume.generate is not None and resume.generate.sub_skill_ids == [h.sub]
    assert set(resume.sub_skill_ids) == {h.sub, h.other}
    # the note is now rebuilt with (the coder gets its text) and the next version is announced
    [note] = h.notes().json()["notes"]
    assert note["status"] == "REBUILDING" and "1.0.1" in note["reason"]
    [patch] = h.logged("WORKFLOW_PATCH_STARTED")
    assert patch.after is not None and patch.after["next_version"] == "1.0.1"
    assert patch.after["sub_skill_ids"] == [str(h.sub)]
    # every state change went through the state-machine service, which audits it by event
    reopened = {(r.entity_type, r.entity_id) for r in h.logged("start_patch_version")}
    assert {str(h.sub), str(h.macro), str(h.wf)} == {e for _, e in reopened}
    assert [r.entity_id for r in h.logged("generate")] == [str(h.sub)]


def test_wg30_the_same_key_answers_the_same_run_without_a_second_start(h: Harness) -> None:
    first = h.open().json()["run"]
    again = h.open()
    assert again.status_code == 202 and again.json()["run"]["id"] == first["id"]
    assert len(h.pipelines.started) == 1


def test_wg30_needs_a_key(h: Harness) -> None:
    assert h.open(key=None).status_code == 400
    assert h.pipelines.started == []


def test_wg30_t02_a_workflow_that_is_not_frozen_or_has_no_queued_note_is_refused(
    h: Harness,
) -> None:
    with h.sessions() as s:
        row = s.get(Workflow, h.wf)
        assert row is not None
        row.state = "CERTIFIED"
        s.commit()
    problem(h.open(), 409, "NOT_FROZEN")
    h.freeze()
    assert h.open().status_code == 202
    # the note is taken: a second patch has nothing queued, and nothing else moves
    with h.sessions() as s:
        for model, ident in ((SubSkill, h.sub), (MacroSkill, h.macro), (Workflow, h.wf)):
            frozen: Any = s.get(model, ident)
            assert frozen is not None
            frozen.state = "FROZEN"
        s.commit()
    problem(h.open(key="patch-key-0002"), 409, "CONFLICT")
    assert len(h.pipelines.started) == 1


def test_wg30_t02_the_frozen_version_is_not_written(h: Harness) -> None:
    with h.sessions() as s:
        before = list(s.scalars(select(WorkflowVersionRow)))
    assert h.open().status_code == 202
    with h.sessions() as s:
        assert list(s.scalars(select(WorkflowVersionRow))) == before  # the freeze writes the next


def test_wg30_t04_other_tenants_unassigned_fdes_and_foreign_ids_get_404(h: Harness) -> None:
    other = h.realm.token(uuid.uuid4(), tenant_id=[str(TENANT_B)])
    unassigned = h.realm.token(FDE_A2)
    for token in (other, unassigned):
        problem(h.open(token=token), 404, "NOT_FOUND")
    problem(h.open(wf=uuid.uuid4()), 404, "NOT_FOUND")
    assert h.pipelines.started == [] and h.state_now(Workflow, h.wf) == "FROZEN"
    assert h.logged("WORKFLOW_PATCH_STARTED") == []


def test_wg30_t04_an_admin_token_is_refused(h: Harness) -> None:
    res = h.open(token=h.admin_a())
    assert res.status_code in (403, 404)
    assert h.pipelines.started == []
