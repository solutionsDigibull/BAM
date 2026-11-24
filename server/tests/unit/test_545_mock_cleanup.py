"""#545: a mock install that fails partway is still removed, not left until the mock API TTL."""

import asyncio
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sbam_workers.sandbox.activity import RunSandboxTests
from temporalio.exceptions import ApplicationError


class PartialMock:
    """The control side accepts the run, then the install fails."""

    def __init__(self) -> None:
        self.installed: list[str] = []
        self.removed: list[str] = []

    def install(self, run_id: str, definitions: Any) -> None:
        self.installed.append(run_id)
        raise ConnectionError("the control side went away after accepting some stubs")

    def remove(self, run_id: str) -> None:
        self.removed.append(run_id)


class Inputs:
    def load(self, *_: Any) -> Any:
        return SimpleNamespace(mocks=[object()])


class Store:
    def finish(self, *_: Any, **__: Any) -> None:
        return None


def stage(mock: Any) -> RunSandboxTests:
    async def isatvon_of(_: Any) -> Any:
        return None

    return RunSandboxTests(
        Inputs(),  # type: ignore[arg-type]
        Store(),  # type: ignore[arg-type]
        isatvon_of,
        None,  # type: ignore[arg-type]
        mock=mock,
    )


def test_545_a_partial_mock_install_is_still_removed() -> None:
    mock, run_id = PartialMock(), uuid.uuid4()
    with pytest.raises(ApplicationError):  # the run ends as an unavailable sandbox, as before
        asyncio.run(stage(mock)._run(SimpleNamespace(), SimpleNamespace(), None, run_id))  # type: ignore[arg-type]
    assert mock.installed == [str(run_id)]
    assert mock.removed == [str(run_id)]  # exactly once
