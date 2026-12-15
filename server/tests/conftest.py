"""Test configuration.

Its presence puts `server/tests` on `sys.path`, so tests can `import fixtures` (issue E0.8).
Shared pytest fixtures go here only when more than one test directory needs them.
"""

# --- invitation fixtures (E-SMTP.3, #1262): the attack suite in tests/security and the API tests
# share one in-process world; they are here because two test directories use them. -------------
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

if TYPE_CHECKING:
    from invitations_harness import InvitationWorld, Invite


@pytest.fixture
def invitation_world(tmp_path: Path) -> Iterator["InvitationWorld"]:
    from invitations_harness import InvitationWorld

    world = InvitationWorld(tmp_path)
    yield world
    world.client.close()


@pytest.fixture
def client(invitation_world: "InvitationWorld") -> TestClient:
    """The app's test client (POST /api/v1/invitations/accept needs no token)."""
    return invitation_world.client


@pytest.fixture
def invite(invitation_world: "InvitationWorld") -> Callable[..., "Invite"]:
    return invitation_world.invite


@pytest.fixture
def expire_invitation(invitation_world: "InvitationWorld") -> Callable[["Invite"], None]:
    return invitation_world.expire_invitation


@pytest.fixture
def consume_invitation(invitation_world: "InvitationWorld") -> Callable[["Invite"], None]:
    return invitation_world.consume_invitation


@pytest.fixture
def membership_count(invitation_world: "InvitationWorld") -> Callable[..., int]:
    return invitation_world.membership_count


@contextmanager
def application_logging_state() -> Iterator[None]:
    """App factories configure process loggers with pytest's temporary stdout.

    Restore their state before that capture stream closes, keeping pytest's own handlers and
    each caller's logging assertions intact. No production logger is disabled for the tests.
    """
    loggers = [
        logging.getLogger(name) for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access")
    ]
    states = [
        (logger.handlers[:], logger.level, logger.disabled, logger.propagate) for logger in loggers
    ]
    try:
        yield
    finally:
        for logger, (handlers, level, disabled, propagate) in zip(loggers, states, strict=True):
            logger.handlers = handlers
            logger.setLevel(level)
            logger.disabled = disabled
            logger.propagate = propagate


@pytest.fixture(autouse=True)
def restore_application_logging() -> Iterator[None]:
    with application_logging_state():
        yield


@pytest.fixture(autouse=True)
def job_recovery_fence() -> Iterator[None]:
    """Isolated-environment recovery fence for the job routines (generation 1, deployment "local",
    25
    s permits)."""
    from datetime import timedelta

    from sbam_api.core.job_command import set_recovery_fence
    from sbam_api.identity.joined_runtime import IsolatedRecoveryFence

    set_recovery_fence(IsolatedRecoveryFence(lifetime=timedelta(seconds=25)))
    try:
        yield
    finally:
        set_recovery_fence(None)
