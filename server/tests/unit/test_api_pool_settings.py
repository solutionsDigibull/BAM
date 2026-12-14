"""Audit P1-3a: the API engine gets pool_timeout and pool_recycle from settings; defaults keep the
behavior (30 s wait) and add only the 30 minute recycle."""

from pathlib import Path
from typing import Any

import pytest
from sbam_api.core.settings import Settings, SettingsError, load_settings
from sbam_api.db.session import api_engine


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


def test_defaults_keep_sqlalchemys_wait_and_add_the_recycle(tmp_path: Path) -> None:
    s = make_settings(tmp_path)
    assert (s.database_pool_timeout, s.database_pool_recycle_seconds) == (30.0, 1800)


def test_values_come_from_the_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATABASE_POOL_TIMEOUT", "5")
    monkeypatch.setenv("DATABASE_POOL_RECYCLE_SECONDS", "600")
    s = make_settings(tmp_path)
    assert (s.database_pool_timeout, s.database_pool_recycle_seconds) == (5.0, 600)


@pytest.mark.parametrize(
    "bad",
    [
        {"database_pool_timeout": 0},
        {"database_pool_timeout": 301},
        {"database_pool_recycle_seconds": -2},
    ],
)
def test_invalid_values_are_refused_at_start(tmp_path: Path, bad: dict[str, object]) -> None:
    with pytest.raises(SettingsError):
        make_settings(tmp_path, **bad)


def test_api_engine_passes_both_to_the_pool(tmp_path: Path) -> None:
    engine = api_engine(
        make_settings(tmp_path, database_pool_timeout=7.5, database_pool_recycle_seconds=900)
    )
    try:
        pool: Any = engine.pool
        assert (pool.size(), pool._max_overflow) == (10, 20)  # unchanged defaults
        assert (pool._timeout, pool._recycle) == (7.5, 900)
    finally:
        engine.dispose()


def test_api_engine_defaults_match_the_previous_wait(tmp_path: Path) -> None:
    engine = api_engine(make_settings(tmp_path))
    try:
        pool: Any = engine.pool
        assert (pool._timeout, pool._recycle) == (30.0, 1800)
    finally:
        engine.dispose()


def test_sqlite_engine_gets_no_pool_arguments(tmp_path: Path) -> None:
    engine = api_engine(make_settings(tmp_path, database_url="sqlite://"))
    engine.dispose()
