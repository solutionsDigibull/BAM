# ruff: noqa: E501
"""Discovery of ACCEPTED FDE invitations into operation-owned provisioning operations, on real PostgreSQL:
exactly one operation per invitation under a concurrent race, deterministic marker, no remote effect, refusal cases
create nothing, and a crashed provider step resumes without a second operation."""

import threading
import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from invitation_execution import NOW, World
from sbam_api.audit.models import AuditLog
from sbam_api.identity.invitation_discovery import discover, marker_for
from sbam_api.identity.models import User
from sbam_api.identity.provisioning_models import ProvisioningOperation
from sbam_api.invitations.models import Invitation
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import migrate

pytest_plugins = ("test_project_tenant_root_postgres",)


@pytest.fixture
def world(root_db: str, tmp_path: Path) -> Iterator[World]:
    migrate(root_db, "upgrade", "head")
    engine = create_engine(
        root_db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    w = World(tmp_path / "unused.sqlite", engine=engine)
    with w.sessions() as s:  # the fixture seeds an operation; discovery must start from none
        s.execute(delete(ProvisioningOperation))
        s.commit()
    yield w
    engine.dispose()


def ops(w: World) -> list[ProvisioningOperation]:
    with w.sessions() as s:
        return list(s.scalars(select(ProvisioningOperation)))


def test_disc01_creates_exactly_one_operation_with_a_deterministic_marker_and_an_audit_row(
    world: World,
) -> None:
    assert discover(world.sessions, world.ctx) == 1
    [op] = ops(world)
    assert (op.source_kind, op.source_id, op.state, op.checkpoint, op.idp_subject) == (
        "INVITATION",
        world.invitation,
        "PENDING",
        "PENDING",
        None,
    )
    assert op.ownership_marker == marker_for(world.invitation) and op.created_by == str(world.actor)
    with world.sessions() as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(
                    AuditLog.action == "PROVISIONING_REQUESTED", AuditLog.entity_id == str(op.id)
                )
            )
            == 1
        )
    assert discover(world.sessions, world.ctx) == 0  # a repeat creates nothing
    assert len(ops(world)) == 1


def test_disc02_concurrent_discoverers_create_one_operation(world: World) -> None:
    barrier, made, errors = threading.Barrier(4), [], []

    def worker() -> None:
        try:
            barrier.wait(timeout=10)
            made.append(discover(world.sessions, world.ctx))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors, errors
    assert sum(made) == 1 and len(ops(world)) == 1


@pytest.mark.parametrize(
    "case",
    ["pending", "membership", "roles", "existing_user", "deleted", "creator", "other_tenant"],
)
def test_disc03_ineligible_invitations_create_nothing(world: World, case: str) -> None:
    if case == "pending":
        world.edit(Invitation, world.invitation, state="PENDING")
    elif case == "membership":
        world.edit(Invitation, world.invitation, membership=True)
    elif case == "roles":
        world.edit(Invitation, world.invitation, roles=["sbam-admin"])
    elif case == "existing_user":
        world.edit(
            User, world.actor, email="RECIPIENT@example.test"
        )  # the address already has a membership
    elif case == "deleted":
        world.edit(Invitation, world.invitation, deleted_at=NOW)
    elif case == "creator":
        world.edit(Invitation, world.invitation, created_by="not-a-user-id")
    if case == "other_tenant":
        from sbam_api.db.repository import TenantContext

        assert discover(world.sessions, TenantContext(uuid.uuid4())) == 0
    else:
        assert discover(world.sessions, world.ctx) == 0
    assert ops(world) == []


def test_disc04_a_crashed_provider_step_resumes_without_a_second_operation(world: World) -> None:
    assert discover(world.sessions, world.ctx) == 1
    [op] = ops(world)
    world.operation = op.id  # the provider double asserts on the operation it is driving
    world.fail = "PENDING"
    assert world.run(operation=op.id) == "RETRY"
    assert (
        discover(world.sessions, world.ctx) == 0 and len(ops(world)) == 1
    )  # the interrupted one is not duplicated
    world.fail, world.now = None, world.now + timedelta(minutes=1)
    assert [world.run(operation=op.id) for _ in range(3)] == ["PREPARED", "ACTIVE", "COMPLETE"]
    assert world.calls == ["PENDING", "PENDING", "PREPARED", "ACTIVE"]
    with world.sessions() as s:
        user = s.get(User, world.subject)
        assert (
            user is not None and user.status == "ACTIVE" and user.email == "recipient@example.test"
        )
