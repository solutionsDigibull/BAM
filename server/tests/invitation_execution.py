"""Reusable invitation execution world; independent sessions and injectable databases."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import Any, cast
from uuid import UUID, uuid4

from sbam_api.audit.models import AuditLog
from sbam_api.db.base import Base
from sbam_api.db.repository import TenantContext
from sbam_api.email_policy.models import PlatformEmailPolicy, TenantEmailDomain, TenantEmailPolicy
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
from sqlalchemy import Engine, Table, create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

NOW = datetime(2026, 12, 3, tzinfo=UTC)


class World:
    def __init__(self, path: Path, engine: Engine | None = None) -> None:
        self.engine = (
            engine
            if engine is not None
            else create_engine(
                f"sqlite:///{path}",
                poolclass=NullPool,
                execution_options={"schema_translate_map": {"sbam": None}},
            )
        )
        self.checked_out = 0
        self._counter_lock = Lock()
        event.listen(self.engine, "checkout", self.checkout)
        event.listen(self.engine, "checkin", self.checkin)
        Base.metadata.create_all(
            self.engine,
            tables=[
                cast(Table, m.__table__)
                for m in (
                    Tenant,
                    User,
                    Invitation,
                    ProvisioningOperation,
                    AuditLog,
                    TenantEmailPolicy,
                    TenantEmailDomain,
                    PlatformEmailPolicy,
                )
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
        with self._counter_lock:
            self.checked_out += 1

    def checkin(self, connection: Any, record: Any) -> None:
        with self._counter_lock:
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

    def allow_only(self, *domains: str) -> None:
        """Put the tenant on an allowlist (setup helper for the email-domain policy tests)."""
        with self.sessions() as s:
            s.add(TenantEmailPolicy(tenant_id=self.ctx.tenant_id, mode="allowlist"))
            for domain in domains:
                s.add(
                    TenantEmailDomain(tenant_id=self.ctx.tenant_id, domain=domain, kind="company")
                )
            s.commit()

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
