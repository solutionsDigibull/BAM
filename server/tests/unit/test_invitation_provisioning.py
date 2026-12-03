"""EXEC: independent sessions, fences, ownership and uncertain provider outcomes (#1384)."""

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from sbam_api.audit.models import AuditLog
from sbam_api.db.base import Base
from sbam_api.db.repository import TenantContext
from sbam_api.identity.invitation_provisioning import step
from sbam_api.identity.models import Tenant, User
from sbam_api.identity.provisioning_models import ProvisioningOperation
from sbam_api.identity.provisioning_provider import (
    ProvisioningConflictError,
    ProvisioningTarget,
    ProvisioningUnavailableError,
)
from sbam_api.identity.provisioning_repository import ProvisioningRepository
from sbam_api.identity.repository import UserRepository
from sbam_api.invitations.models import Invitation
from sbam_api.invitations.repository import InvitationRepository
from sqlalchemy import Table, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

NOW = datetime(2026, 12, 3, tzinfo=UTC)


class World:
    def __init__(self, path: Path) -> None:
        self.engine = create_engine(
            f"sqlite:///{path}",
            poolclass=NullPool,
            execution_options={"schema_translate_map": {"sbam": None}},
        )
        self.checked_out = 0
        event.listen(self.engine, "checkout", self.checkout)
        event.listen(self.engine, "checkin", self.checkin)
        Base.metadata.create_all(
            self.engine,
            tables=[
                cast(Table, m.__table__)
                for m in (Tenant, User, Invitation, ProvisioningOperation, AuditLog)
            ],
        )
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        self.ctx = TenantContext(uuid4())
        self.actor, self.invitation, self.operation, self.subject = (uuid4() for _ in range(4))
        self.now = NOW
        self.calls: list[str] = []
        self.fail: str | None = None
        self.conflict = False
        self.after: Callable[[], None] = lambda: None
        with self.sessions() as s:
            s.add(
                Tenant(
                    id=self.ctx.tenant_id,
                    name="Synthetic",
                    status="ACTIVE",
                    keycloak_org_id=str(uuid4()),
                )
            )
            UserRepository(s, self.ctx).add(
                User(
                    id=self.actor,
                    keycloak_sub=str(self.actor),
                    email="admin@example.test",
                    portal_roles=["sbam-admin"],
                    status="ACTIVE",
                )
            )
            InvitationRepository(s, self.ctx).add(
                Invitation(
                    id=self.invitation,
                    email="recipient@example.test",
                    roles=["sbam-fde"],
                    state="ACCEPTED",
                    token_hash="a" * 64,
                    expires_at=NOW + timedelta(days=1),
                    accepted_at=NOW - timedelta(seconds=1),
                    created_by=str(self.actor),
                )
            )
            ProvisioningRepository(s, self.ctx).add(
                ProvisioningOperation(
                    tenant_id=self.ctx.tenant_id,
                    id=self.operation,
                    source_kind="INVITATION",
                    source_id=self.invitation,
                    request_snapshot={"email": "recipient@example.test", "roles": ["sbam-fde"]},
                    ownership_marker=uuid4(),
                    state="PENDING",
                    created_by=str(self.actor),
                )
            )
            s.commit()

    def checkout(self, connection: Any, record: Any, proxy: Any) -> None:
        self.checked_out += 1

    def checkin(self, connection: Any, record: Any) -> None:
        self.checked_out -= 1

    def call(self, stage: str) -> None:
        assert self.checked_out == 0
        with self.sessions() as s:
            operation = ProvisioningRepository(s, self.ctx).get(self.operation)
            assert operation is not None and operation.lease_owner is not None
            assert operation.state == stage
        self.calls.append(stage)
        self.after()
        if self.fail == stage:
            raise ProvisioningConflictError() if self.conflict else ProvisioningUnavailableError()

    def prepare(self, target: ProvisioningTarget) -> str:
        self.call("PENDING")
        return str(self.subject)

    def activate(self, target: ProvisioningTarget, subject: str) -> None:
        assert subject == str(self.subject)
        self.call("PREPARED")
        with self.sessions() as s:
            user = UserRepository(s, self.ctx).get(self.subject)
            assert user is not None and user.status in {"INVITED", "ACTIVE", "DEACTIVATED"}

    def deliver_setup(self, target: ProvisioningTarget, subject: str) -> None:
        self.call("ACTIVE")
        with self.sessions() as s:
            user = UserRepository(s, self.ctx).get(self.subject)
            assert user is not None and user.status == "ACTIVE"

    def run(self, operation: UUID | None = None, ctx: TenantContext | None = None) -> str:
        return step(
            self.sessions,
            ctx or self.ctx,
            operation or self.operation,
            self,
            clock=lambda: self.now,
        )

    def edit(self, table: type[Any], id: UUID, **values: Any) -> None:
        with self.sessions() as s:
            row = s.get(table, id)
            assert row is not None
            for key, value in values.items():
                setattr(row, key, value)
            s.commit()

    def row(self) -> ProvisioningOperation:
        with self.sessions() as s:
            row = ProvisioningRepository(s, self.ctx).get(self.operation)
            assert row is not None
            return row


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    w = World(tmp_path / "execution.sqlite")
    yield w
    assert w.checked_out == 0
    w.engine.dispose()


def test_exec_t01_three_committed_checkpoints_no_transaction_across_provider(world: World) -> None:
    assert world.run() == "PREPARED"
    assert world.row().idp_subject == str(world.subject)
    assert world.run() == "ACTIVE"
    assert world.run() == "COMPLETE"
    assert world.run() == "COMPLETE"
    assert world.calls == ["PENDING", "PREPARED", "ACTIVE"]
    with world.sessions() as s:
        assert len(UserRepository(s, world.ctx).list()) == 2
        user = UserRepository(s, world.ctx).get(world.subject)
        assert user is not None and user.status == "ACTIVE"


@pytest.mark.parametrize("stage", ["PENDING", "PREPARED", "ACTIVE"])
@pytest.mark.parametrize("conflict", [False, True])
def test_exec_t02_uncertain_outcome_retains_checkpoint_subject_and_retries(
    world: World, stage: str, conflict: bool
) -> None:
    while world.row().state != stage:
        world.run()
    world.fail, world.conflict = stage, conflict
    assert world.run() == "RETRY"
    row = world.row()
    assert row.state == row.checkpoint == stage
    assert row.idp_subject == (None if stage == "PENDING" else str(world.subject))
    assert row.last_error_code == (
        "IDP_CONFLICT"
        if conflict
        else "DELIVERY_UNAVAILABLE" if stage == "ACTIVE" else "IDP_UNAVAILABLE"
    )
    assert world.run() == "NO_WORK"
    world.now += timedelta(minutes=1)
    world.fail = None
    assert world.run() == {"PENDING": "PREPARED", "PREPARED": "ACTIVE", "ACTIVE": "COMPLETE"}[stage]


@pytest.mark.parametrize("change", ["pending", "revoked", "actor", "suspended", "roles", "deleted"])
def test_exec_t03_current_authority_refused_before_any_remote_call(
    world: World, change: str
) -> None:
    if change == "pending":
        world.edit(Invitation, world.invitation, state="PENDING")
    elif change == "revoked":
        world.edit(Invitation, world.invitation, state="REVOKED")
    elif change == "actor":
        world.edit(User, world.actor, portal_roles=["sbam-fde"])
    elif change == "suspended":
        world.edit(Tenant, world.ctx.tenant_id, status="SUSPENDED")
    elif change == "roles":
        world.edit(Invitation, world.invitation, roles=["sbam-admin"])
    else:
        world.edit(User, world.actor, deleted_at=NOW)
    assert world.run() == "REFUSED"
    assert not world.calls
    assert world.row().attempts == 0


def test_exec_t04_exact_id_scope_no_work_and_exhausted_claim(world: World) -> None:
    assert world.run(ctx=TenantContext(uuid4())) == "NO_WORK"
    assert world.run(operation=uuid4()) == "NO_WORK"
    with world.sessions() as s:
        row = ProvisioningRepository(s, world.ctx).get(world.operation)
        assert row is not None
        row.attempts = 10
        s.commit()
    assert world.run() == "NO_WORK"
    assert not world.calls


def test_exec_t05_expired_fence_cannot_publish_remote_result(world: World) -> None:
    world.after = lambda: setattr(world, "now", NOW + timedelta(minutes=3))
    assert world.run() == "LOST_LEASE"
    assert world.row().state == "PENDING" and world.row().idp_subject is None
    world.after = lambda: None
    assert world.run() == "PREPARED"
    assert world.row().lease_fence == 2


def test_exec_t06_revoked_during_activation_denies_local_membership(world: World) -> None:
    assert world.run() == "PREPARED"
    world.after = lambda: world.edit(User, world.actor, status="DEACTIVATED")
    assert world.run() == "REFUSED"
    row = world.row()
    assert row.state == "FAILED" and row.checkpoint == "PREPARED"
    assert row.idp_subject == str(world.subject)
    with world.sessions() as s:
        user = UserRepository(s, world.ctx).get(world.subject)
        assert user is not None and user.status == "DEACTIVATED"
        assert user.idp_sync_pending_at is not None
    assert world.run() == "NO_WORK"
    assert world.calls == ["PENDING", "PREPARED"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "DEACTIVATED"),
        ("email", "other@example.test"),
        ("created_by", "other"),
        ("portal_roles", ["sbam-admin"]),
    ],
)
def test_exec_t07_modified_mirror_never_reenabled(world: World, field: str, value: Any) -> None:
    assert world.run() == "PREPARED"
    world.edit(User, world.subject, **{field: value})
    assert world.run() == "REFUSED"
    assert world.calls == ["PENDING"]


def test_exec_t08_claim_id_cannot_select_other_due_operation(world: World) -> None:
    with world.sessions() as s:
        repo = ProvisioningRepository(s, world.ctx)
        assert repo.claim(NOW, uuid4(), timedelta(seconds=10), operation_id=uuid4()) is None
        row = repo.get(world.operation)
        assert row is not None and row.attempts == 0


@pytest.mark.parametrize("stage", ["PENDING", "PREPARED", "ACTIVE"])
def test_exec_t09_tenth_failure_is_terminal_without_losing_checkpoint(
    world: World, stage: str
) -> None:
    while world.row().state != stage:
        world.run()
    world.edit(ProvisioningOperation, world.operation, attempts=9)
    world.fail = stage
    assert world.run() == "FAILED"
    row = world.row()
    assert row.attempts == 10 and row.checkpoint == stage
    assert row.idp_subject == (None if stage == "PENDING" else str(world.subject))
    world.now += timedelta(hours=2)
    assert world.run() == "NO_WORK"


def test_exec_t10_activation_after_expiry_keeps_local_membership_invited(world: World) -> None:
    assert world.run() == "PREPARED"
    world.after = lambda: setattr(world, "now", NOW + timedelta(minutes=3))
    assert world.run() == "LOST_LEASE"
    with world.sessions() as s:
        user = UserRepository(s, world.ctx).get(world.subject)
        assert user is not None and user.status == "INVITED"
    assert world.row().state == "PREPARED"
    world.after = lambda: None
    assert world.run() == "ACTIVE"


def test_exec_t11_foreign_mirror_cannot_be_adopted_or_deactivated(world: World) -> None:
    with world.sessions() as s:
        UserRepository(s, world.ctx).add(
            User(
                id=world.subject,
                keycloak_sub=str(world.subject),
                email="other@example.test",
                portal_roles=["sbam-admin"],
                status="ACTIVE",
                created_by="other",
            )
        )
        s.commit()
    assert world.run() == "REFUSED"
    assert world.row().state == "FAILED" and world.row().idp_subject is None
    assert world.calls == ["PENDING"]
    with world.sessions() as s:
        user = UserRepository(s, world.ctx).get(world.subject)
        assert user is not None and user.status == "ACTIVE" and user.email == "other@example.test"


def test_exec_t12_approval_and_unaccepted_operations_are_not_consumed(world: World) -> None:
    world.edit(
        ProvisioningOperation,
        world.operation,
        state="AWAITING_ACCEPTANCE",
        checkpoint="AWAITING_ACCEPTANCE",
    )
    assert world.run() == "NO_WORK" and not world.calls
    with world.sessions() as s:
        operation = ProvisioningRepository(s, world.ctx).add(
            ProvisioningOperation(
                tenant_id=world.ctx.tenant_id,
                source_kind="APPROVAL",
                source_id=uuid4(),
                request_snapshot={
                    "purpose": "CREATE",
                    "target_email": "privileged@example.test",
                    "target_role": "sbam-admin",
                    "tenant_id": str(world.ctx.tenant_id),
                },
                ownership_marker=uuid4(),
                state="PENDING",
                created_by=str(world.actor),
            )
        )
        s.commit()
    assert world.run(operation=operation.id) == "NO_WORK" and not world.calls


def test_exec_t13_expired_before_provider_start_performs_no_remote_call(world: World) -> None:
    times = iter([NOW, NOW + timedelta(minutes=3)])
    assert (
        step(world.sessions, world.ctx, world.operation, world, clock=lambda: next(times))
        == "LOST_LEASE"
    )
    assert not world.calls and world.row().state == "PENDING"


def test_exec_t14_hidden_foreign_subject_collision_preserves_foreign_row(world: World) -> None:
    other = TenantContext(uuid4())
    with world.sessions() as s:
        UserRepository(s, other).add(
            User(
                id=world.subject,
                keycloak_sub=str(world.subject),
                email="foreign@example.test",
                portal_roles=["sbam-admin"],
                status="ACTIVE",
                created_by="foreign",
            )
        )
        s.commit()
    assert world.run() == "RETRY"
    assert world.row().last_error_code == "IDP_CONFLICT"
    assert world.row().state == "PENDING" and world.row().idp_subject is None
    assert world.calls == ["PENDING"]
    with world.sessions() as s:
        user = UserRepository(s, other).get(world.subject)
        assert user is not None and user.status == "ACTIVE" and user.email == "foreign@example.test"


@pytest.mark.parametrize("publication", ["checkpoint", "retry", "reject"])
def test_exec_t15_delayed_post_provider_validation_cannot_publish_expired_lease(
    world: World, monkeypatch: pytest.MonkeyPatch, publication: str
) -> None:
    import sbam_api.identity.invitation_provisioning as execution

    assert world.run() == "PREPARED"
    source = execution._source
    calls = 0

    def delayed(*args: Any) -> ProvisioningTarget:
        nonlocal calls
        result = source(*args)
        calls += 1
        if calls == 2:
            world.now += timedelta(minutes=3)
            if publication == "reject":
                raise execution.ExecutionRefusedError()
        return result

    monkeypatch.setattr(execution, "_source", delayed)
    world.fail = "PREPARED" if publication == "retry" else None
    assert world.run() == "LOST_LEASE"
    row = world.row()
    assert row.state == row.checkpoint == "PREPARED" and row.lease_owner is not None
    with world.sessions() as s:
        user = UserRepository(s, world.ctx).get(world.subject)
        assert user is not None and user.status == "INVITED" and user.idp_sync_pending_at is None


@pytest.mark.parametrize("blocking", ["mirror", "audit"])
def test_exec_t16_delayed_final_writes_rollback_membership_and_checkpoint(
    world: World, monkeypatch: pytest.MonkeyPatch, blocking: str
) -> None:
    import sbam_api.identity.invitation_provisioning as execution

    assert world.run() == "PREPARED"
    if blocking == "mirror":
        mirror = execution._mirror
        calls = 0

        def delayed_mirror(*args: Any, **kwargs: Any) -> User:
            nonlocal calls
            result = mirror(*args, **kwargs)
            calls += 1
            if calls == 2:
                world.now += timedelta(minutes=3)
            return result

        monkeypatch.setattr(execution, "_mirror", delayed_mirror)
    else:
        audit = execution._audit

        def delayed_audit(session: Session, row: ProvisioningOperation, action: str) -> None:
            audit(session, row, action)
            if action == "PROVISIONING_ACTIVE":
                world.now += timedelta(minutes=3)

        monkeypatch.setattr(execution, "_audit", delayed_audit)
    assert world.run() == "LOST_LEASE"
    assert world.row().state == "PREPARED"
    with world.sessions() as s:
        user = UserRepository(s, world.ctx).get(world.subject)
        assert user is not None and user.status == "INVITED"


def test_exec_login_gate_t01_late_remote_enable_requires_durable_active(world: World) -> None:
    from sbam_api.core.auth import CurrentUser, LogSecurityAudit
    from sbam_api.core.conventions import ApiError
    from sbam_api.identity.service import SqlUserDirectory

    assert world.run() == "PREPARED"
    identity = CurrentUser(
        world.subject,
        str(world.subject),
        world.ctx.tenant_id,
        frozenset({"sbam-fde"}),
        email="recipient@example.test",
        email_verified=True,
        session_id="synthetic-session",
    )
    directory = SqlUserDirectory(lambda: world.sessions, LogSecurityAudit())
    # The provider finishes enabling after the claimant's two-minute lease.
    world.after = lambda: setattr(world, "now", NOW + timedelta(minutes=3))
    assert world.run() == "LOST_LEASE"
    assert world.row().state == world.row().checkpoint == "PREPARED"
    with pytest.raises(ApiError) as failure:
        directory.sync(identity)
    assert failure.value.status == 401
    with world.sessions() as session:
        mirror = UserRepository(session, world.ctx).get(world.subject)
        assert mirror is not None and mirror.status == "INVITED"
    # A current claim reconciles the same subject and commits ACTIVE first.
    world.after = lambda: None
    assert world.run() == "ACTIVE"
    assert directory.sync(identity) == frozenset({"sbam-fde"})
