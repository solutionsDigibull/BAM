"""A3 on the worker: a deployed worker refuses to boot without per-tenant routing (no override)."""

from typing import TypedDict

import pytest
from pydantic import ValidationError
from sbam_workers.settings import WorkerSettings


class WorkerBase(TypedDict):
    temporal_host: str
    database_url: str


BASE: WorkerBase = {"temporal_host": "t:7233", "database_url": "postgresql://u@h/d"}


@pytest.mark.parametrize("env", ["production", "staging", "prod"])
def test_wa3_deployed_worker_without_routing_refuses(env: str) -> None:
    with pytest.raises(ValidationError, match="DB_ROUTING"):
        WorkerSettings(**BASE, sbam_env=env, db_routing="off", _env_file=None)  # type: ignore[call-arg]


def test_wa3_development_worker_keeps_off_and_deployed_on_is_not_refused_for_routing() -> None:
    WorkerSettings(**BASE, sbam_env="development", db_routing="off", _env_file=None)  # type: ignore[call-arg]
    try:
        WorkerSettings(**BASE, sbam_env="production", db_routing="on", _env_file=None)  # type: ignore[call-arg]
    except ValidationError as exc:
        assert "DB_ROUTING" not in str(exc)
