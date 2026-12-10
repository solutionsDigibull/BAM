"""Audit P1-4: blocking database / file work in `async def` handlers must not stall the event loop.

Each test makes the blocking step sleep 0.3 s (`loop_lag.Stall`) and, while the route is inside it,
asks `/health/live` for an answer, which must come back well inside that 0.3 s. The routes run on
the real app and auth chain (SQLite harness); Temporal is a fake. What this cannot show: how a
PostgreSQL connection or lock wait behaves (the pg-backed tests and the pg security gate cover it).
"""

import asyncio
import threading
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from loop_lag import BUDGET_SECONDS, STALL_SECONDS, Stall, async_client, live, served_during
from sbam_api.builds import patch_decision
from sbam_api.core.health import default_checks, health_router
from sbam_api.db.base import utcnow
from sbam_api.repo_choice import service as repo_choice_service
from sbam_api.sow import approve as sow_approve
from sbam_api.sow.repository import SowImpactRepository
from sbam_contracts.api import API_BASE
from sqlalchemy.orm import Session, sessionmaker
from test_core_app import make_settings
from test_held_patch_api import Harness


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    yield Harness(tmp_path)


def _slow_request(
    h: Harness, client: httpx.AsyncClient, method: str, path: str, **kwargs: Any
) -> Any:
    headers = {"authorization": f"Bearer {h.fde()}", **kwargs.pop("headers", {})}

    async def send() -> httpx.Response:
        return await client.request(method, f"{API_BASE}{path}", headers=headers, **kwargs)

    return send


def _assert_not_blocked(stall: Stall, lag: float, slow: httpx.Response) -> None:
    assert stall.calls >= 1
    assert lag < BUDGET_SECONDS, f"the event loop was blocked for {lag:.3f} s"
    assert slow.elapsed.total_seconds() >= STALL_SECONDS  # the stub really ran inside the route


# --- builds: accept / reject a held patch (`_decide`) -------------------------------------------


@pytest.mark.parametrize(
    ("what", "step"),
    [("accept", "decided"), ("accept", "accept"), ("reject", "reject")],
)
def test_p1_4_deciding_a_held_patch_does_not_block_the_loop(
    h: Harness, monkeypatch: pytest.MonkeyPatch, what: str, step: str
) -> None:
    h.correct()
    stall = Stall(getattr(patch_decision, step))
    monkeypatch.setattr(patch_decision, step, stall)
    headers = {"Idempotency-Key": "p14-decide-held-key"}
    if what == "accept":
        headers["If-Match"] = h.etag()

    async def scenario() -> tuple[httpx.Response, float]:
        async with async_client(h.client.app) as client:
            slow = _slow_request(h, client, "POST", h.url("/" + what), headers=headers, json={})
            answered, pinged, lag = await served_during(stall, slow, lambda: live(client))
            assert pinged.status_code == 200
            return answered, lag

    res, lag = asyncio.run(scenario())
    assert res.status_code == 202, res.text
    assert res.json()["decision"] == {"accept": "ACCEPTED", "reject": "REJECTED"}[what]
    _assert_not_blocked(stall, lag, res)
    assert len(h.fake.signals) == 1  # the decision and the retry signal still happen, once


# --- repo choice: the pending-question read ------------------------------------------------------


def test_p1_4_answering_a_repo_question_does_not_block_the_loop(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    stall = Stall(repo_choice_service._pending_question)
    monkeypatch.setattr(repo_choice_service, "_pending_question", stall)
    path = f"/projects/{h.project}/workflows/{h.wf}/sub-skills/{h.sub}/repo-answer"

    async def scenario() -> tuple[httpx.Response, float]:
        async with async_client(h.client.app) as client:
            slow = _slow_request(
                h,
                client,
                "POST",
                path,
                headers={"Idempotency-Key": "repo-answer-p14"},
                json={"action": "NO_REPO"},
            )
            answered, pinged, lag = await served_during(stall, slow, lambda: live(client))
            assert pinged.status_code == 200
            return answered, lag

    res, lag = asyncio.run(scenario())
    assert res.status_code == 409  # nothing is asked of this build: the answer path ran to its end
    _assert_not_blocked(stall, lag, res)


# --- the session of a Temporal-calling route is closed off the loop ----------------------------
# `with sessions() as session` ends with `close()`, which rolls back a transaction still open (a
# replayed idempotency key, an early return): a database round trip. The stub makes that close
# slow, for the sessions the handler opens on the loop thread only (the auth path's sessions are
# opened in worker threads and are not the subject).


def _slow_closing(h: Harness, stall: Stall) -> None:
    loop_thread = threading.get_ident()  # `asyncio.run` below runs in this thread

    class SlowClose(Session):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.opened_on_loop = threading.get_ident() == loop_thread

        def close(self) -> None:
            if self.opened_on_loop:
                stall()
            super().close()

    h.client.app.state.sessions = sessionmaker(  # type: ignore[attr-defined]
        h.sessions.kw["bind"], class_=SlowClose, expire_on_commit=False
    )


def _w(h: Harness, tail: str) -> str:
    """A path under a Workflow that does not exist: the handler opens its session, then 404s."""
    return f"/projects/{h.project}/workflows/{uuid.uuid4()}{tail}"


SESSION_ROUTES: dict[str, Callable[[Harness], tuple[str, str, dict[str, str]]]] = {
    "isatvon-generate": lambda h: ("POST", _w(h, "/generate"), {}),
    "isatvon-rebuild": lambda h: ("POST", _w(h, "/rebuild"), {}),
    "isatvon-regenerate-macro": lambda h: (
        "POST",
        _w(h, f"/macro-skills/{uuid.uuid4()}/regenerate"),
        {},
    ),
    "isatvon-regenerate-sub": lambda h: (
        "POST",
        _w(h, f"/sub-skills/{uuid.uuid4()}/regenerate"),
        {},
    ),
    "knowledge-rebuild": lambda h: ("POST", f"/projects/{h.project}/knowledge/rebuild", {}),
    "pipeline-start": lambda h: ("POST", f"/projects/{h.project}/pipeline/start", {}),
    "request-change-new-version": lambda h: (
        "POST",
        _w(h, "/request-change/new-version"),
        {"Idempotency-Key": "p14-new-version-key"},
    ),
    "patch-generate": lambda h: (
        "POST",
        _w(h, "/patch/generate"),
        {"Idempotency-Key": "p14-patch-generate-key"},
    ),
    "sow-regenerate": lambda h: ("POST", f"/projects/{h.project}/sow/regenerate", {}),
    "sow-approve": lambda h: ("POST", f"/projects/{h.project}/sow/versions/1/approve", {}),
}


@pytest.mark.parametrize("route", sorted(SESSION_ROUTES))
def test_p1_4_closing_the_request_scoped_session_does_not_block_the_loop(
    h: Harness, route: str
) -> None:
    method, path, headers = SESSION_ROUTES[route](h)
    stall = Stall()
    _slow_closing(h, stall)
    body = {"sha256": "0" * 64} if route == "sow-approve" else None

    async def scenario() -> tuple[httpx.Response, float]:
        async with async_client(h.client.app) as client:
            slow = _slow_request(h, client, method, path, headers=headers, json=body)
            answered, pinged, lag = await served_during(stall, slow, lambda: live(client))
            assert pinged.status_code == 200
            return answered, lag

    res, lag = asyncio.run(scenario())
    # the handler's own session(s), each closed once: approve looks, then prepares
    assert stall.calls == (2 if route == "sow-approve" else 1)
    _assert_not_blocked(stall, lag, res)


# --- the relay and the redelivery check of an approval -------------------------------------------


@pytest.mark.parametrize("step", ["pending_approvals", "of_version", "_workflow_exists"])
def test_p1_4_the_approval_relay_reads_off_the_loop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, step: str
) -> None:
    from sbam_contracts.pipeline import PipelineStage
    from test_a03_approval_delivery import Harness as RelayHarness

    h = RelayHarness(tmp_path)
    try:
        h.fail_signal = True
        assert h.approve(h.sha()).status_code == 503
        h.fail_signal = False
        h.age()
        if step == "_workflow_exists":  # the pipeline moved on: is this approval already taken?
            h.pipeline.stage = PipelineStage.SOW
        owner, name = (
            (SowImpactRepository, "of_version") if step == "of_version" else (sow_approve, step)
        )
        stall = Stall(getattr(owner, name))
        monkeypatch.setattr(owner, name, stall)

        async def scenario() -> tuple[tuple[int, int], float]:
            def relay() -> Any:
                when = utcnow() + sow_approve.RELAY_MIN_AGE
                return sow_approve.redeliver_pending(h.sessions, h.get_pipeline, when)

            outcome, _, lag = await served_during(stall, relay, lambda: asyncio.sleep(0))
            return outcome, lag

        outcome, lag = asyncio.run(scenario())
        assert stall.calls == 1
        assert outcome == ((0, 1) if step == "_workflow_exists" else (1, 0))
        assert lag < BUDGET_SECONDS, f"the event loop was blocked for {lag:.3f} s"
    finally:
        type(h.pipeline.get_workflow_handle("x")).signal = h.restore  # type: ignore[method-assign]
        h.unlisten()


# --- readiness: the storage probe writes a file -------------------------------------------------


def test_p1_4_the_storage_readiness_probe_does_not_block_the_loop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = make_settings(tmp_path)
    storage_check = default_checks(settings)["storage"]
    real_write = Path.write_bytes
    stall = Stall()

    def slow_write(self: Path, data: bytes) -> int:
        if self.name.startswith(".ready-"):
            stall()
        return real_write(self, data)

    monkeypatch.setattr(Path, "write_bytes", slow_write)
    app = FastAPI()
    app.include_router(health_router({"storage": storage_check}))

    async def scenario() -> tuple[httpx.Response, float]:
        async with async_client(app) as client:
            ready = lambda: client.get("/health/ready")  # noqa: E731
            answered, pinged, lag = await served_during(stall, ready, lambda: live(client))
            assert pinged.status_code == 200
            return answered, lag

    res, lag = asyncio.run(scenario())
    assert res.status_code == 200 and res.json()["checks"] == {"storage": "ok"}
    _assert_not_blocked(stall, lag, res)
