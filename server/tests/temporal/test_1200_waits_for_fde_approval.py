"""#1200 (BUG-15, FT-82) on Temporal's time-skipping server: the pipeline never approves the SOW by
itself. With no `sow_approved` signal it stays at WAIT_SOW_APPROVAL and the project in
SOW_REVIEW, past the reminder; only the FDE's signal moves it on, and `approve_sow` is recorded
in that FDE's name. A regeneration (resume at the SOW stage) waits for a new approval too."""

import uuid
from datetime import timedelta

from pipeline_db import PROJECT_ROW, new_project, state_of, workflow_rows
from sbam_api.audit.models import AuditLog
from sbam_contracts.pipeline import Cancel, PipelineStage, ResumeState
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from test_project_pipeline import FDE, TENANT, approve, environment, finish, run, start, until


def _approve_sow_actors(sessions: sessionmaker[Session], project: uuid.UUID) -> list[str]:
    with sessions() as s:
        rows = s.scalars(
            select(AuditLog).where(
                AuditLog.entity_id == str(project), AuditLog.action == "approve_sow"
            )
        )
        return [r.actor_id for r in rows]


def test_1200_t01_no_approval_no_progress_then_the_fde_signal_moves_it() -> None:
    async def scenario(sessions: sessionmaker[Session]) -> None:
        project = new_project(sessions, TENANT)
        async with environment() as env:
            handle = await start(env, sessions, project)
            await until(handle, PipelineStage.WAIT_SOW_APPROVAL)
            await env.sleep(timedelta(days=3, hours=1))  # past the reminder: it only reminds
            await env.sleep(timedelta(days=4))
            status = await until(handle, PipelineStage.WAIT_SOW_APPROVAL)
            assert status.waiting_for == "sow_approved" and status.workflow_id is None
            assert state_of(sessions, PROJECT_ROW, project) == "SOW_REVIEW"
            assert workflow_rows(sessions, project) == []
            assert _approve_sow_actors(sessions, project) == []

            await approve(handle)  # the FDE's approval (the API sends it after POST .../approve)
            await until(handle, PipelineStage.WAIT_GENERATE)
            assert state_of(sessions, PROJECT_ROW, project) == "WORKFLOW_CREATED"
            assert _approve_sow_actors(sessions, project) == [FDE]
            await handle.signal("cancel", Cancel(reason="test done", actor_id=FDE))
            await finish(handle)

    run(scenario)


def test_1200_t02_a_regeneration_waits_for_a_new_approval() -> None:
    async def scenario(sessions: sessionmaker[Session]) -> None:
        # what POST P/sow/regenerate starts (sow/regenerate.py): resume at SOW, no approval carried
        project = new_project(sessions, TENANT, state="SOW_GENERATING")
        okf = uuid.uuid4()
        resume = ResumeState(stage=PipelineStage.SOW, refs={"knowledge": okf, "okf": okf})
        async with environment() as env:
            handle = await start(env, sessions, project, resume=resume)
            await until(handle, PipelineStage.WAIT_SOW_APPROVAL)
            await env.sleep(timedelta(hours=1))
            status = await until(handle, PipelineStage.WAIT_SOW_APPROVAL)
            assert status.waiting_for == "sow_approved"
            assert state_of(sessions, PROJECT_ROW, project) == "SOW_REVIEW"
            assert workflow_rows(sessions, project) == []
            assert _approve_sow_actors(sessions, project) == []
            await handle.signal("cancel", Cancel(reason="test done", actor_id=FDE))
            await finish(handle)

    run(scenario)
