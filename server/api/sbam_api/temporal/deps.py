"""Request dependencies for the run endpoints. Each is built once per app, on first use.

Who may call is decided by the authorization chain (`sbam_api.core.auth`, #48), not here.
"""

import asyncio

from fastapi import Request
from sqlalchemy.orm import Session, sessionmaker
from starlette.datastructures import State
from temporalio.client import Client

from sbam_api.core.settings import Settings
from sbam_api.db.session import build_sessions
from sbam_api.temporal.client import OrchestratorUnavailable, connect

_lock = asyncio.Lock()


def session_factory(request: Request) -> sessionmaker[Session]:
    state = request.app.state
    if getattr(state, "sessions", None) is None:
        state.sessions = build_sessions(state.settings)
    sessions: sessionmaker[Session] = state.sessions
    return sessions


async def temporal_client(request: Request) -> Client:
    """The app's Temporal client, connected on first use. Unreachable -> 503 (retried next call)."""
    return await app_temporal(request.app.state)


async def app_temporal(state: State) -> Client:
    """`temporal_client` for callers that hold the app state, not a request (readiness)."""
    if getattr(state, "temporal", None) is None:
        async with _lock:
            if getattr(state, "temporal", None) is None:
                settings: Settings = state.settings
                try:
                    state.temporal = await connect(
                        settings.temporal_host, settings.temporal_namespace
                    )
                except RuntimeError:
                    raise OrchestratorUnavailable() from None
    client: Client = state.temporal
    return client
