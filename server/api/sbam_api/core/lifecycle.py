"""Graceful shutdown (audit P1-5): close what the app opened, so a deploy ends its database sockets
instead of dropping them (PostgreSQL would hold them until a TCP reset or the idle timeouts).

Nothing here runs at startup. `close_app_resources` only reads `app.state`: it never builds an
engine or a pool that was not already built, and one failing step never stops the others.
"""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine

from sbam_api.core.health import KEYCLOAK_JWKS_CLIENT
from sbam_api.core.shared_http import close_shared_client
from sbam_api.preflight.checks import BIFROST_PROBE_CLIENT
from sbam_api.staging.http import close_staging_client

log = logging.getLogger("sbam_api.lifecycle")


def _dispose_sessions(sessions: Any) -> None:
    """A plain sessionmaker's engine, or a routed one's principal pools (+ its legacy engine)."""
    manager = getattr(sessions, "manager", None)
    if manager is not None:
        manager.close()
        legacy = getattr(sessions, "legacy", None)
        if legacy is not None:
            _dispose_sessions(legacy)
        return
    bind = sessions.kw.get("bind")
    if isinstance(bind, Engine):
        bind.dispose()


def _steps(state: Any) -> list[tuple[str, Callable[[], None]]]:
    steps: list[tuple[str, Callable[[], None]]] = []
    if (sessions := getattr(state, "sessions", None)) is not None:
        steps.append(("sessions", lambda: _dispose_sessions(sessions)))
    for engine in getattr(state, "health_engines", ()):
        steps.append(("health engine", engine.dispose))
    for client in getattr(state, "platform_clients", ()):
        steps.append(("platform client", client.close))
    from sbam_api.core import build_metrics

    steps.append(("build gauge engine", build_metrics.close))
    return steps


async def close_app_resources(state: Any) -> None:
    """Dispose the app's engines and routed pools, and let go of its Temporal client.

    The Temporal SDK's `Client` has no close call (its connection ends with the object), so the
    reference is dropped; it is reconnected on the next use, as on first use.
    """
    for name, step in _steps(state):
        try:
            await asyncio.to_thread(step)
        except Exception as exc:  # shutdown must finish; type only, no detail
            log.warning(
                "shutdown step failed", extra={"step": name, "exc_type": type(exc).__name__}
            )
    try:
        await close_staging_client(state)  # the staging proxy's shared HTTP client
    except Exception as exc:
        log.warning(
            "shutdown step failed", extra={"step": "staging client", "exc_type": type(exc).__name__}
        )
    for name, attribute in (
        ("keycloak jwks client", KEYCLOAK_JWKS_CLIENT),
        ("bifrost preflight client", BIFROST_PROBE_CLIENT),
    ):
        try:
            await close_shared_client(state, attribute)
        except Exception as exc:
            log.warning(
                "shutdown step failed", extra={"step": name, "exc_type": type(exc).__name__}
            )
    if getattr(state, "temporal", None) is not None:
        state.temporal = None
