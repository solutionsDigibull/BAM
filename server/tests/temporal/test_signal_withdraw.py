"""The safety rest of the signal template (commit first, signal outside the lock, sweep re-sends,
bounded, compensate): `withdraw_signal` fixes a signal's fate in the workflow's single thread, so
the API compensates ONLY after the workflow itself reports `withdrawn`. Real Temporal time-skipping
server."""

from datetime import timedelta
from typing import Any

from pipeline_db import new_project
from sbam_contracts.pipeline import Cancel, Generate, PipelineStage
from sqlalchemy.orm import Session, sessionmaker
from test_project_pipeline import FDE, TENANT, approve, environment, finish, run, start, until


async def _at_wait_generate(env: Any, sessions: sessionmaker[Session]) -> Any:
    project = new_project(sessions, TENANT)
    handle = await start(env, sessions, project)
    await until(handle, PipelineStage.WAIT_SOW_APPROVAL)
    await approve(handle)
    await until(handle, PipelineStage.WAIT_GENERATE)
    return handle


def _generate(key: str) -> Generate:
    return Generate(sub_skill_ids=[], idempotency_key=key, actor_id=FDE)


def test_sig01_a_withdrawn_signal_is_ignored_when_it_arrives_late() -> None:
    async def scenario(sessions: sessionmaker[Session]) -> None:
        async with environment() as env:
            handle = await _at_wait_generate(env, sessions)
            assert await handle.query("signal_outcome", "k-late") == "unseen"
            await handle.signal("withdraw_signal", "k-late")
            assert await handle.query("signal_outcome", "k-late") == "withdrawn"
            await handle.signal(
                "generate", _generate("k-late")
            )  # the committed signal finally arrives
            await env.sleep(timedelta(minutes=5))
            status = await until(handle, PipelineStage.WAIT_GENERATE)  # NOT consumed: still waiting
            assert status.waiting_for == "generate"
            assert await handle.query("signal_outcome", "k-late") == "withdrawn"
            await handle.signal("cancel", Cancel(reason="test done", actor_id=FDE))
            await finish(handle)

    run(scenario)


def test_sig02_withdrawing_an_applied_signal_never_unapplies_it_and_a_resend_is_a_no_op() -> None:
    """The handlers are plain single-threaded state transitions, so the ordering guarantee is
    testable
    directly: applied stays applied under a racing withdraw, and a re-send of the same key changes
    nothing."""
    from sbam_workers.pipeline.project_pipeline import ProjectPipeline

    wf = ProjectPipeline()
    wf.on_generate(_generate("k-applied"))
    wf.on_generate(_generate("k-applied"))  # the sweep's re-send: deduped on the key
    wf.on_withdraw("k-applied")  # a racing withdraw after consumption
    assert wf.signal_outcome("k-applied") == "applied"
    assert wf.generate is not None and wf.generate.idempotency_key == "k-applied"
    wf2 = ProjectPipeline()
    wf2.on_withdraw("k-w")  # withdraw first ...
    wf2.on_generate(_generate("k-w"))  # ... then the late signal: no effect
    assert wf2.generate is None and wf2.signal_outcome("k-w") == "withdrawn"


def test_sig03_a_second_generate_with_another_key_is_ignored_not_applied() -> None:
    async def scenario(sessions: sessionmaker[Session]) -> None:
        async with environment() as env:
            handle = await _at_wait_generate(env, sessions)
            await handle.signal("generate", _generate("k-first"))
            await handle.signal("generate", _generate("k-second"))
            assert await handle.query("signal_outcome", "k-first") == "applied"
            assert (
                await handle.query("signal_outcome", "k-second") == "ignored"
            )  # compensable: it had no effect
            await handle.signal("cancel", Cancel(reason="test done", actor_id=FDE))
            await finish(handle)

    run(scenario)
