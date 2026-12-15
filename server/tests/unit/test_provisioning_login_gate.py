"""LOGIN-GATE: signed identity alone never activates an operation-bound membership (#1386)."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from sbam_api.core.auth import CurrentUser, LogSecurityAudit
from sbam_api.core.conventions import ApiError
from sbam_api.db.base import Base
from sbam_api.db.repository import TenantContext
from sbam_api.email_policy.models import PlatformEmailPolicy, TenantEmailDomain, TenantEmailPolicy
from sbam_api.identity.models import Tenant, User
from sbam_api.identity.provisioning_models import ProvisioningOperation
from sbam_api.identity.provisioning_repository import ProvisioningRepository
from sbam_api.identity.repository import UserRepository
from sbam_api.identity.service import SqlUserDirectory
from sbam_api.invitations.models import Invitation
from sqlalchemy import Table, create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool


class World:
    def __init__(self, path: Path) -> None:
        self.engine = create_engine(
            f"sqlite:///{path}",
            poolclass=NullPool,
            execution_options={"schema_translate_map": {"sbam": None}},
        )
        Base.metadata.create_all(
            self.engine,
            tables=[
                cast(Table, m.__table__)
                for m in (
                    Tenant,
                    User,
                    ProvisioningOperation,
                    Invitation,
                    TenantEmailPolicy,
                    TenantEmailDomain,
                    PlatformEmailPolicy,
                )
            ],
        )
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        self.ctx = TenantContext(uuid4())
        self.subject = uuid4()
        self.identity = CurrentUser(
            self.subject,
            str(self.subject),
            self.ctx.tenant_id,
            frozenset({"sbam-fde"}),
            email="recipient@example.test",
            email_verified=True,
            session_id="synthetic-session",
        )
        self.directory = SqlUserDirectory(lambda: self.sessions, LogSecurityAudit())
        with self.sessions() as s:
            s.add(Tenant(id=self.ctx.tenant_id, name="Synthetic Gate", status="ACTIVE"))
            s.commit()

    def mirror(self, status: str = "ACTIVE", ctx: TenantContext | None = None) -> None:
        with self.sessions() as s:
            UserRepository(s, ctx or self.ctx).add(
                User(
                    id=self.subject,
                    keycloak_sub=str(self.subject),
                    email="recipient@example.test",
                    portal_roles=["sbam-fde"],
                    status=status,
                    created_by="synthetic-operator",
                )
            )
            s.commit()

    def binding(
        self, state: str, checkpoint: str | None = None, ctx: TenantContext | None = None
    ) -> None:
        with self.sessions() as s:
            scope = ctx or self.ctx
            ProvisioningRepository(s, scope).add(
                ProvisioningOperation(
                    tenant_id=scope.tenant_id,
                    source_kind="INVITATION",
                    source_id=uuid4(),
                    request_snapshot={"email": "recipient@example.test", "roles": ["sbam-fde"]},
                    ownership_marker=uuid4(),
                    idp_subject=str(self.subject),
                    state=state,
                    checkpoint=checkpoint or state,
                    created_by="synthetic-operator",
                )
            )
            s.commit()

    def status(self) -> str | None:
        with self.sessions() as s:
            row = UserRepository(s, self.ctx).get(self.subject)
            return row.status if row else None


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    value = World(tmp_path / "login.sqlite")
    yield value
    value.engine.dispose()


@pytest.mark.parametrize(
    "state,checkpoint",
    [
        ("PREPARED", "PREPARED"),
        ("FAILED", "PREPARED"),
        ("ACTIVE", "ACTIVE"),
        ("COMPLETE", "COMPLETE"),
        ("FAILED", "ACTIVE"),
        ("FAILED", "COMPLETE"),
    ],
)
@pytest.mark.parametrize("mirror", [None, "INVITED", "ACTIVE", "DEACTIVATED"])
def test_login_gate_t01_durable_checkpoint_and_active_membership_required(
    world: World, state: str, checkpoint: str, mirror: str | None
) -> None:
    if mirror is not None:
        world.mirror(mirror)
    world.binding(state, checkpoint)
    if checkpoint in {"ACTIVE", "COMPLETE"} and mirror == "ACTIVE":
        assert world.directory.sync(world.identity) == frozenset({"sbam-fde"})
    else:
        with pytest.raises(ApiError) as failure:
            world.directory.sync(world.identity)
        assert failure.value.status == 401
    assert world.status() == mirror


@pytest.mark.parametrize("status", [None, "ACTIVE"])
def test_login_gate_t02_legacy_subjects_keep_existing_behavior(
    world: World, status: str | None
) -> None:
    if status is not None:
        world.mirror(status)
    assert world.directory.sync(world.identity) == frozenset({"sbam-fde"})
    assert world.status() == "ACTIVE"


def test_login_gate_t02b_an_invited_subject_needs_a_durable_onboarding_record(world: World) -> None:
    """RED item B: a verified mailbox alone never activates; an unexpired PENDING invitation does,
    once."""
    world.mirror("INVITED")
    assert world.directory.sync(world.identity) == frozenset()  # no record: stays INVITED, no roles
    assert world.status() == "INVITED"
    with world.sessions() as s:
        s.add(
            Invitation(
                tenant_id=world.ctx.tenant_id, email="recipient@example.test", roles=["sbam-fde"],
                membership=False, state="PENDING", token_hash="kc-direct:" + uuid4().hex,
                expires_at=datetime.now(UTC) + timedelta(days=1), resend_count=0, row_version=1,
            )
        )  # fmt: skip
        s.commit()
    assert world.directory.sync(world.identity) == frozenset({"sbam-fde"})
    assert world.status() == "ACTIVE"
    with world.sessions() as s:  # single use: spent by the activation
        assert s.query(Invitation).one().state == "ACCEPTED"


def test_login_gate_t03_ambiguous_creation_binding_fails_closed(world: World) -> None:
    world.mirror()
    world.binding("ACTIVE")
    world.binding("COMPLETE")
    with pytest.raises(ApiError) as failure:
        world.directory.sync(world.identity)
    assert failure.value.status == 401


def test_login_gate_t04_other_tenant_binding_cannot_grant_membership(world: World) -> None:
    other = TenantContext(uuid4())
    world.mirror(ctx=other)
    world.binding("ACTIVE", ctx=other)
    with pytest.raises(ApiError) as failure:
        world.directory.sync(world.identity)
    assert failure.value.code.value == "TENANT_MISMATCH"
    assert world.status() is None


def test_login_gate_t05_cached_identity_cannot_bypass_new_checkpoint_gate(world: World) -> None:
    world.mirror("INVITED")
    world.binding("PREPARED")
    # Reuse the identical CurrentUser to model a still-valid signed access token.
    for _ in range(2):
        with pytest.raises(ApiError) as failure:
            world.directory.sync(world.identity)
        assert failure.value.status == 401
    assert world.status() == "INVITED"


def test_login_gate_t06_profile_email_refresh_after_activation_is_not_a_new_creation(
    world: World,
) -> None:
    from dataclasses import replace

    world.mirror()
    world.binding("COMPLETE")
    changed = replace(world.identity, email="verified-new@example.test")
    assert world.directory.sync(changed) == frozenset({"sbam-fde"})
    with world.sessions() as s:
        row = UserRepository(s, world.ctx).get(world.subject)
        assert row is not None and row.email == changed.email
