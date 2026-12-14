"""Audit P1-3 (b, c) and P1-5: a small readiness pool that reuses the app's Temporal client, and a
shutdown that disposes what the app opened without changing startup."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sbam_api.core import build_metrics
from sbam_api.core.health import default_checks
from sbam_api.core.lifecycle import close_app_resources
from sbam_api.core.settings import Settings, load_settings
from sbam_api.main import create_app
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


def make_settings(tmp_path: Path, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "database_url": "postgresql://sbam@127.0.0.1:1/sbam",
        "storage_root": tmp_path,
        "temporal_host": "127.0.0.1:1",
        "keycloak_issuer": "http://127.0.0.1:1/realms/sbam",
        "keycloak_audience": "sbam-api",
        **overrides,
    }
    return load_settings(_env_file=None, **values)


def test_the_readiness_engine_has_a_one_connection_pool(tmp_path: Path) -> None:
    engines: list[Any] = []
    default_checks(make_settings(tmp_path), engines=engines)
    (engine,) = engines
    pool = engine.pool
    assert (pool.size(), pool._max_overflow, pool._timeout) == (1, 0, 2.0)
    engine.dispose()


def test_the_readiness_engine_on_sqlite_gets_no_pool_arguments(tmp_path: Path) -> None:
    engines: list[Any] = []
    default_checks(make_settings(tmp_path, database_url="sqlite://"), engines=engines)
    assert len(engines) == 1  # built without pool_size: SQLite pools do not take it


def test_the_temporal_check_reuses_the_apps_client(tmp_path: Path) -> None:
    calls: list[str] = []

    class Service:
        async def check_health(self) -> bool:
            calls.append("health")
            return True

    shared = SimpleNamespace(service_client=Service())

    async def app_client() -> Any:
        calls.append("client")
        return shared

    checks = default_checks(make_settings(tmp_path), temporal_client=app_client)
    assert asyncio.run(_await(checks["temporal"])) is True
    assert asyncio.run(_await(checks["temporal"])) is True
    assert calls == ["client", "health", "client", "health"]  # no second connection is made


def test_an_unreachable_temporal_still_reads_as_not_ready(tmp_path: Path) -> None:
    from sbam_api.core.health import _run
    from sbam_api.temporal.client import OrchestratorUnavailable

    async def unreachable() -> Any:
        raise OrchestratorUnavailable()

    checks = default_checks(make_settings(tmp_path), temporal_client=unreachable)
    assert asyncio.run(_run("temporal", checks["temporal"])) is False


async def _await(check: Any) -> bool:
    return bool(await check())


def disposable(log: list[str], name: str) -> Any:
    engine = create_engine("sqlite://")

    def dispose(close: bool = True) -> None:
        log.append(name)

    engine.dispose = dispose  # type: ignore[method-assign]
    return engine


def test_shutdown_disposes_every_engine_and_drops_the_temporal_client() -> None:
    log: list[str] = []
    state = SimpleNamespace(
        sessions=sessionmaker(disposable(log, "api")),
        health_engines=[disposable(log, "health")],
        platform_clients=[SimpleNamespace(close=lambda: log.append("platform"))],
        temporal=object(),
    )
    asyncio.run(close_app_resources(state))
    assert sorted(log) == ["api", "health", "platform"]
    assert state.temporal is None


def test_shutdown_closes_routed_pools_and_the_shadow_legacy_engine() -> None:
    log: list[str] = []
    legacy = sessionmaker(disposable(log, "legacy"))
    routed = SimpleNamespace(
        manager=SimpleNamespace(close=lambda: log.append("pools")), legacy=legacy
    )
    asyncio.run(close_app_resources(SimpleNamespace(sessions=routed)))
    assert sorted(log) == ["legacy", "pools"]


def test_shutdown_builds_nothing_and_survives_a_failing_step() -> None:
    log: list[str] = []

    def boom() -> None:
        raise RuntimeError("secret-host:5432 refused")

    state = SimpleNamespace(
        health_engines=[SimpleNamespace(dispose=boom), disposable(log, "second")]
    )
    asyncio.run(close_app_resources(state))  # the failure does not stop the next step
    assert log == ["second"]
    assert not hasattr(state, "sessions")  # no engine was built just to be closed


def test_the_gauge_engine_is_disposed_and_rebuilt_on_demand() -> None:
    log: list[str] = []
    build_metrics._engine = disposable(log, "gauge")
    build_metrics.close()
    assert log == ["gauge"] and build_metrics._engine is None
    build_metrics.close()  # nothing open: a no-op
    assert log == ["gauge"]


def test_the_lifespan_disposes_on_exit_and_builds_nothing_on_start(tmp_path: Path) -> None:
    log: list[str] = []
    ok = _ok
    app = create_app(
        make_settings(tmp_path, database_url="sqlite://"),
        {"db": ok, "storage": ok, "temporal": ok, "keycloak_jwks": ok},
    )
    with TestClient(app) as client:
        assert not hasattr(app.state, "sessions")  # startup builds no engine
        app.state.sessions = sessionmaker(disposable(log, "api"))
        app.state.temporal = object()
        assert client.get("/health/live").status_code == 200
        assert log == []  # nothing is disposed while serving
    assert log == ["api"]
    assert app.state.temporal is None


async def _ok() -> bool:
    return True


def test_create_app_wires_the_health_engine_for_shutdown(tmp_path: Path) -> None:
    app = create_app(make_settings(tmp_path))
    assert len(app.state.health_engines) == 1  # the default checks registered theirs
    for engine in app.state.health_engines:
        engine.dispose()


@pytest.fixture(autouse=True)
def _no_gauge_engine() -> Any:
    yield
    build_metrics._engine = None
