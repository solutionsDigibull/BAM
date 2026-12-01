"""Test configuration.

Its presence puts `server/tests` on `sys.path`, so tests can `import fixtures` (issue E0.8).
Shared pytest fixtures go here only when more than one test directory needs them.
"""

# --- invitation fixtures (E-SMTP.3, #1262): the attack suite in tests/security and the API tests
# share one in-process world; they are here because two test directories use them. -------------
from collections.abc import Callable, Iterator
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
