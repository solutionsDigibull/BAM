"""In-process world for the invitation API (E-SMTP.3): the real app and SQL on SQLite, two tenants,
a fake Keycloak. Shared by tests/api/test_1262_invitations_api.py and the pytest fixtures in
tests/security/conftest.py (`client`, `invite`, `expire_invitation`, `consume_invitation`,
`membership_count`). Nothing here needs Docker."""

import sys
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).parent / "api"))  # the api tests' own helpers

from fastapi.testclient import TestClient
from sbam_api.audit.models import AuditLog
from sbam_api.core.auth import Auth, TokenVerifier
from sbam_api.db.session import make_sessionmaker
from sbam_api.email.models import EmailOutbox
from sbam_api.email_policy.models import (
    PlatformEmailPolicy,
    TenantEmailDomain,
    TenantEmailPolicy,
)
from sbam_api.identity.models import Tenant, User
from sbam_api.identity.service import SqlUserDirectory
from sbam_api.invitations.config import InvitationConfig
from sbam_api.invitations.models import Invitation
from sbam_api.main import create_app
from sbam_api.projects.repository import SqlMemberships
from sbam_contracts.api import API_BASE
from sbam_contracts.identity import UserStatus
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker
from test_auth import (
    ADMIN_A,
    AUDIENCE,
    ISSUER,
    TENANT_A,
    TENANT_B,
    FakeJwks,
    Realm,
)
from test_core_app import ALL_OK, make_settings
from test_identity import Audit
from test_projects import ADMIN, ADMIN_B, sqlite_engine

ACCEPT = f"{API_BASE}/invitations/accept"


@dataclass(frozen=True)
class Invite:
    id: uuid.UUID
    token: str
    email: str
    tenant_id: uuid.UUID


class InvitationWorld:
    def __init__(self, tmp_path: Path, config: InvitationConfig | None = None) -> None:
        self.realm = Realm()
        engine = sqlite_engine()
        for table in (
            Invitation.__table__,
            EmailOutbox.__table__,
            TenantEmailPolicy.__table__,
            TenantEmailDomain.__table__,
            PlatformEmailPolicy.__table__,
            User.metadata.tables["sbam.project_members"],
        ):
            table.create(engine, checkfirst=True)  # type: ignore[attr-defined]
        self.sessions: sessionmaker[Session] = make_sessionmaker(engine)
        auth = Auth(
            TokenVerifier(ISSUER, AUDIENCE, FakeJwks(self.realm)),
            memberships=SqlMemberships(lambda: self.sessions),
            audit=Audit(),
            directory=SqlUserDirectory(lambda: self.sessions, Audit()),
        )
        app = create_app(make_settings(tmp_path), ALL_OK, auth)
        app.state.sessions = self.sessions
        app.state.invitation_config = config or InvitationConfig()
        self.client = TestClient(app)
        # SQLite here is one shared connection (StaticPool): requests are serialised. The accept
        # statement's atomicity under real concurrency is a PostgreSQL property (integration).
        self._one_at_a_time = threading.Lock()
        with self.sessions() as s:
            s.add_all([Tenant(id=TENANT_A, name="Tenant A"), Tenant(id=TENANT_B, name="Tenant B")])
            s.commit()
        assert self.call("GET", "/me", self.admin_a()).status_code == 200
        assert self.call("GET", "/me", self.admin_b()).status_code == 200

    # --- calls -----------------------------------------------------------------------------
    def call(self, method: str, path: str, token: str | None = None, **kwargs: Any) -> Any:
        headers = dict(kwargs.pop("headers", {}))
        if token:
            headers["authorization"] = f"Bearer {token}"
        return self.client.request(method, f"{API_BASE}{path}", headers=headers, **kwargs)

    def admin_a(self) -> str:
        return self.realm.token(ADMIN_A, **ADMIN)

    def admin_b(self) -> str:
        return self.realm.token(ADMIN_B, tenant_id=[str(TENANT_B)], **ADMIN)

    def accept(self, token: str) -> Any:
        with self._one_at_a_time:
            return self.client.post(ACCEPT, json={"token": token})

    # --- the five fixtures' bodies ---------------------------------------------------------
    def invite(
        self, email: str = "new.person@example.com", *, tenant: str = "a", roles: Any = None
    ) -> Invite:
        """Create an invitation as that tenant's admin, plus the INVITED users-mirror row the
        provisioning story will create, and read the raw token back from the queued email."""
        admin = self.admin_a() if tenant == "a" else self.admin_b()
        tenant_id = TENANT_A if tenant == "a" else TENANT_B
        res = self.call(
            "POST",
            "/admin/invitations",
            admin,
            json={"email": email, "roles": roles or ["sbam-fde"]},
        )
        assert res.status_code == 201, res.text
        with self.sessions() as s:
            s.add(
                User(
                    id=uuid.uuid4(),
                    tenant_id=tenant_id,
                    keycloak_sub=str(uuid.uuid4()),
                    email=email,
                    portal_roles=[],
                    status=UserStatus.INVITED.value,
                )
            )
            s.commit()
        return Invite(
            uuid.UUID(res.json()["id"]), self.token_of(res.json()["id"]), email, tenant_id
        )

    def token_of(self, invitation_id: str) -> str:
        """The raw token as the recipient sees it: the last email queued for this invitation."""
        with self.sessions() as s:
            row = s.scalars(
                select(EmailOutbox)
                .where(EmailOutbox.idempotency_key.startswith(f"invitation:{invitation_id}:"))
                .order_by(EmailOutbox.created_at.desc(), EmailOutbox.idempotency_key.desc())
            ).first()
            assert row is not None and row.context is not None
            return str(parse_qs(urlsplit(row.context["accept_url"]).query)["token"][0])

    def expire_invitation(self, invite: Invite | uuid.UUID) -> None:
        invitation_id = invite.id if isinstance(invite, Invite) else invite
        with self.sessions() as s:
            s.execute(
                update(Invitation)
                .where(Invitation.id == invitation_id)
                .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )
            s.commit()

    def consume_invitation(self, invite: Invite) -> None:
        assert self.accept(invite.token).status_code == 200

    def membership_count(self, email: str, tenant_id: uuid.UUID = TENANT_A) -> int:
        """ACTIVE users-mirror rows for this address in the tenant."""
        with self.sessions() as s:
            return int(
                s.scalar(
                    select(func.count(User.id)).where(
                        User.tenant_id == tenant_id,
                        func.lower(User.email) == email.lower(),
                        User.status == UserStatus.ACTIVE.value,
                    )
                )
                or 0
            )

    def row(self, invitation_id: uuid.UUID) -> Invitation:
        with self.sessions() as s:
            row = s.get(Invitation, invitation_id)
            assert row is not None
            s.expunge(row)
            return row

    def audit_actions(self) -> list[str]:
        with self.sessions() as s:
            return list(s.scalars(select(AuditLog.action).order_by(AuditLog.id)))
