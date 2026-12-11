"""Audit P1-2: the worker's mirror pool and activity threads are settings, defaults unchanged."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError
from sbam_workers import bootstrap, mirror, registry
from sbam_workers.settings import WorkerSettings
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

PG = "postgresql://sbam:pw@127.0.0.1:1/sbam"


def settings(**overrides: Any) -> WorkerSettings:
    values: dict[str, Any] = {"temporal_host": "temporal:7233", "database_url": PG, **overrides}
    return WorkerSettings(_env_file=None, **values)  # type: ignore[call-arg]


def test_defaults_are_what_the_engine_and_pool_did_before() -> None:
    s = settings()
    assert (s.database_pool_size, s.database_max_overflow, s.database_pool_timeout) == (5, 10, 30.0)
    assert s.activity_threads == 16
    assert s.activity_concurrency == 16


def test_values_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "DATABASE_POOL_SIZE": "3",
        "DATABASE_MAX_OVERFLOW": "1",
        "DATABASE_POOL_TIMEOUT": "7.5",
        "DATABASE_POOL_RECYCLE_SECONDS": "600",
        "ACTIVITY_THREADS": "8",
        "ACTIVITY_MAX_CONCURRENT": "24",
    }.items():
        monkeypatch.setenv(name, value)
    s = settings()
    assert (s.database_pool_size, s.database_max_overflow) == (3, 1)
    assert (s.database_pool_timeout, s.database_pool_recycle_seconds) == (7.5, 600)
    assert (s.activity_threads, s.activity_concurrency) == (8, 24)


def test_concurrency_follows_the_threads_unless_set(monkeypatch: pytest.MonkeyPatch) -> None:
    assert settings(activity_threads=4).activity_concurrency == 4
    monkeypatch.setenv("ACTIVITY_MAX_CONCURRENT", "")  # Compose passes "" when unset
    assert settings(activity_threads=4).activity_concurrency == 4


@pytest.mark.parametrize(
    "bad",
    [
        {"database_pool_size": 0},
        {"database_max_overflow": -1},
        {"database_pool_timeout": 0},
        {"activity_threads": 0},
        {"activity_max_concurrent": 0},
    ],
)
def test_invalid_values_are_refused_at_start(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        settings(**bad)


def test_mirror_engine_gets_the_pool_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    conf = settings(
        database_pool_size=3,
        database_max_overflow=1,
        database_pool_timeout=7.5,
        database_pool_recycle_seconds=600,
    )
    monkeypatch.setattr(mirror, "WorkerSettings", lambda: conf)
    monkeypatch.setattr(mirror, "_sessions", None)
    try:
        engine = mirror.sessions().kw["bind"]  # lazy: no connection is opened
        pool = engine.pool
        assert (pool.size(), pool._max_overflow, pool._timeout, pool._recycle) == (3, 1, 7.5, 600)
    finally:
        mirror.dispose()


def test_sqlite_mirror_gets_no_pool_arguments() -> None:
    assert mirror.pool_options(settings(database_url="sqlite://")) == {}


def test_dispose_closes_the_engine_and_the_next_use_rebuilds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_engine("sqlite://")
    disposed: list[bool] = []
    monkeypatch.setattr(engine, "dispose", lambda: disposed.append(True))
    monkeypatch.setattr(mirror, "_sessions", sessionmaker(engine))
    mirror.dispose()
    assert disposed == [True]
    assert mirror._sessions is None
    mirror.dispose()  # nothing built: a no-op
    assert disposed == [True]


def test_dispose_closes_routed_pools(monkeypatch: pytest.MonkeyPatch) -> None:
    closed: list[bool] = []
    routed = SimpleNamespace(manager=SimpleNamespace(close=lambda: closed.append(True)))
    monkeypatch.setattr(mirror, "_sessions", routed)
    mirror.dispose()
    assert closed == [True]


def test_every_queue_worker_is_capped_at_the_given_concurrency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sbam_contracts.runs import TaskQueue

    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(registry, "load_all", lambda: None)
    monkeypatch.setattr(registry, "collect", lambda queue: ([], []))
    monkeypatch.setattr(bootstrap, "Worker", lambda client, **kw: seen.append(kw))
    with ThreadPoolExecutor(1) as executor:
        bootstrap.build_workers(None, list(TaskQueue)[:2], executor, 6)  # type: ignore[arg-type]
    assert [kw["max_concurrent_activities"] for kw in seen] == [6, 6]


def test_serve_sizes_the_executor_and_the_workers_from_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sbam_contracts.runs import TaskQueue

    threads: list[int] = []
    caps: list[int] = []
    real = ThreadPoolExecutor

    def recording_executor(max_workers: int, **kw: Any) -> ThreadPoolExecutor:
        threads.append(max_workers)
        return real(max_workers, **kw)

    async def connect(*args: Any) -> object:
        return object()

    async def run_startup(*args: Any) -> None:
        return None

    disposed: list[str] = []

    async def close_llm_http() -> None:
        disposed.append("llm-http")

    async def close_sandbox_http() -> None:
        disposed.append("sandbox-http")

    monkeypatch.setattr(bootstrap, "ThreadPoolExecutor", recording_executor)
    monkeypatch.setattr(bootstrap, "connect", connect)

    def build_workers(client: Any, queues: Any, executor: Any, cap: int) -> list[Any]:
        caps.append(cap)
        return []

    monkeypatch.setattr(bootstrap, "build_workers", build_workers)
    monkeypatch.setattr(registry, "run_startup", run_startup)
    monkeypatch.setattr(mirror, "dispose", lambda: disposed.append("mirror"))
    monkeypatch.setattr(bootstrap, "close_llm_client", close_llm_http)
    monkeypatch.setattr(bootstrap, "close_sandbox_client", close_sandbox_http)

    async def go() -> None:
        stop = asyncio.Event()
        stop.set()
        conf = settings(activity_threads=5, activity_max_concurrent=7, heartbeat_file="/dev/null")
        await bootstrap.serve(conf, [TaskQueue.INGEST], stop=stop)

    asyncio.run(go())
    assert (threads, caps) == ([5], [7])
    # all three released once the workers have stopped
    assert disposed == ["llm-http", "sandbox-http", "mirror"]
