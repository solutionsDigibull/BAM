"""Liveness and readiness.

Bodies carry only check names and ok/fail, plus each bulkhead's ok/saturated: no hosts, versions or
errors.
"""

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import httpx
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import Engine
from starlette.datastructures import State
from temporalio.client import Client

from sbam_api.core.bulkhead import REGISTRY
from sbam_api.core.settings import Settings, deployed_env, jwks_url
from sbam_api.core.shared_http import shared_client
from sbam_api.db.session import API_TIMEOUTS, engine_url, make_engine, ping

KEYCLOAK_JWKS_CLIENT = "health_keycloak_client"

Check = Callable[[], Awaitable[bool]]
CHECK_TIMEOUT_SECONDS = 2.0
log = logging.getLogger("sbam_api.health")


def _probe_pool(database_url: str) -> dict[str, Any]:
    """One connection, no overflow. SQLite (tests) has no sized pool, so only PostgreSQL gets it."""
    if not engine_url(database_url).startswith("postgresql"):
        return {}
    return {"pool_size": 1, "max_overflow": 0, "pool_timeout": CHECK_TIMEOUT_SECONDS}


def default_checks(
    settings: Settings,
    *,
    state: State | None = None,
    temporal_client: Callable[[], Awaitable[Client]] | None = None,
    engines: list[Engine] | None = None,
) -> dict[str, Check]:
    """`temporal_client` is the app's shared client (`temporal.deps.app_temporal`): the check then
    reuses it instead of opening a second connection. `engines` collects what the checks hold open,
    so the app's shutdown can dispose it. `state` is `app.state`, for `keycloak_jwks`'s shared HTTP
    client (one per app, not one per readiness probe); a caller that never runs that check (most
    tests) can omit it."""
    state = state if state is not None else State()
    jwks = jwks_url(settings)

    # Two probes every few seconds need one connection, not the API's pool; a probe that cannot get
    # it in a moment is a failed check (the check itself times out at CHECK_TIMEOUT_SECONDS).
    engine = make_engine(  # lazy: connects on the first check
        settings.database_url,
        timeouts=API_TIMEOUTS,
        **_probe_pool(settings.database_url),
    )
    if engines is not None:
        engines.append(engine)

    async def database() -> bool:
        return await asyncio.to_thread(ping, engine)

    async def database_role() -> bool:
        """Not ready while connected as an owner / superuser / BYPASSRLS role (audit R10)."""
        from sbam_api.db.role_guard import privilege_problems

        def probe() -> bool:
            with engine.connect() as conn:
                return not privilege_problems(conn)

        return await asyncio.to_thread(probe)

    async def storage() -> bool:
        # Write + delete a probe file: os.access(W_OK) misses Windows ACLs and some RO mounts.
        # Disk I/O (a hung network mount blocks for as long as it hangs): a thread, not the loop.
        probe = settings.storage_root / f".ready-{os.getpid()}"

        def write_and_remove() -> bool:
            probe.write_bytes(b"ok")
            probe.unlink()
            return True

        return await asyncio.to_thread(write_and_remove)

    clients: list[Client] = []  # connected once, reused by later checks

    async def temporal() -> bool:
        if temporal_client is not None:
            return await (await temporal_client()).service_client.check_health()
        if not clients:
            host, namespace = settings.temporal_host, settings.temporal_namespace
            clients.append(await Client.connect(host, namespace=namespace))
        return await clients[0].service_client.check_health()

    async def keycloak_jwks() -> bool:
        client = shared_client(
            state, KEYCLOAK_JWKS_CLIENT, lambda: httpx.AsyncClient(timeout=CHECK_TIMEOUT_SECONDS)
        )
        response = await client.get(jwks)
        return response.status_code == 200 and "keys" in response.json()

    checks: dict[str, Check] = {
        "db": database,
        "storage": storage,
        "temporal": temporal,
        "keycloak_jwks": keycloak_jwks,
    }
    if deployed_env(settings.sbam_env):  # a deployed API never serves as an owner role (R10)
        checks["db_role"] = database_role
    return checks


async def _run(name: str, check: Check) -> bool:
    try:
        return await asyncio.wait_for(check(), CHECK_TIMEOUT_SECONDS)
    except Exception as exc:  # any failure, including timeout, means "fail"
        log.warning("readiness check failed", extra={"check": name, "exc_type": type(exc).__name__})
        return False


async def _prerequisites(info: Mapping[str, Check]) -> dict[str, str]:
    names = list(info)
    outcomes = await asyncio.gather(
        *(asyncio.wait_for(info[n](), CHECK_TIMEOUT_SECONDS) for n in names),
        return_exceptions=True,
    )
    return {
        n: ("unknown" if isinstance(o, BaseException) else "ok" if o else "missing")
        for n, o in zip(names, outcomes, strict=True)
    }


def health_router(
    checks: Mapping[str, Check], info: Mapping[str, Check] | None = None
) -> APIRouter:
    """`info` lines are shown under `prerequisites` as ok / missing / unknown and never change the
    status: a stack that waits for a one-off setup step is healthy (#925)."""

    router = APIRouter(tags=["health"])

    @router.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/health/ready")
    async def ready() -> JSONResponse:
        names = list(checks)
        results = await asyncio.gather(*(_run(n, checks[n]) for n in names))
        report: dict[str, Any] = {
            n: "ok" if ok else "fail" for n, ok in zip(names, results, strict=True)
        }
        healthy = all(results)
        # Informational: a saturated dependency fails fast on its own; it does not make the API
        # unready (that would pull a healthy replica out for a slow scanner).
        bulkheads = {b.name: "saturated" if b.saturated else "ok" for b in REGISTRY}
        body: dict[str, Any] = {
            "status": "ok" if healthy else "fail",
            "checks": report,
            "bulkheads": bulkheads,
        }
        if info:
            body["prerequisites"] = await _prerequisites(info)
        return JSONResponse(body, status_code=200 if healthy else 503)

    return router
