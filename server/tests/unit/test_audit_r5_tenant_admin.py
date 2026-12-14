"""Audit R5 (#1270): the operator creates, lists, suspends and reactivates tenants, audited."""

import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
from sbam_api.audit.models import AuditLog
from sbam_api.core.conventions import ApiError
from sbam_api.db.base import Base
from sbam_api.email.models import EmailOutbox
from sbam_api.email_policy.models import PlatformEmailPolicy, TenantEmailDomain, TenantEmailPolicy
from sbam_api.identity import tenant_admin as admin
from sbam_api.identity.models import Tenant, User
from sbam_api.invitations.config import InvitationConfig
from sbam_api.invitations.models import Invitation
from sbam_contracts.identity import TenantStatus
from sqlalchemy import Table, create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

OP = "manish"


class FakeOrgs:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.created: list[tuple[uuid.UUID, str]] = []
        self.deleted: list[str] = []

    def create(self, tenant_id: uuid.UUID, name: str) -> str:
        if self.fail:
            raise ApiError(503, "IDP_UNAVAILABLE", "down")  # type: ignore[arg-type]
        self.created.append((tenant_id, name))
        return f"org-{tenant_id}"

    def delete(self, org_id: str) -> None:
        self.deleted.append(org_id)


@pytest.fixture
def session() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        execution_options={"schema_translate_map": {"sbam": None}},
    )
    tables = cast(
        "list[Table]",
        [
            Tenant.__table__,
            User.__table__,
            Invitation.__table__,
            EmailOutbox.__table__,
            AuditLog.__table__,
            TenantEmailPolicy.__table__,
            TenantEmailDomain.__table__,
            PlatformEmailPolicy.__table__,
        ],
    )
    Base.metadata.create_all(engine, tables=tables)
    return sessionmaker(engine, expire_on_commit=False)()


def audits(session: Session, action: str) -> list[AuditLog]:
    return list(session.scalars(select(AuditLog).where(AuditLog.action == action)))


def test_create_makes_the_row_the_organization_and_an_audit_row(session: Session) -> None:
    orgs = FakeOrgs()
    made = admin.create_tenant(session, orgs, name="  Acme   Corp ", operator=OP)
    assert made.name == "Acme Corp" and made.status == "ACTIVE"
    assert made.keycloak_org_id == f"org-{made.id}" and orgs.created == [(made.id, "Acme Corp")]
    [row] = audits(session, "TENANT_CREATED")
    assert row.actor_id == "operator:manish" and row.tenant_id == made.id
    assert [t.id for t in admin.list_tenants(session)] == [made.id]


def test_a_duplicate_name_is_refused_ignoring_case(session: Session) -> None:
    admin.create_tenant(session, FakeOrgs(), name="Acme", operator=OP)
    with pytest.raises(admin.TenantAdminError, match="already exists"):
        admin.create_tenant(session, FakeOrgs(), name="ACME", operator=OP)


def test_no_row_is_kept_when_the_identity_provider_refuses(session: Session) -> None:
    with pytest.raises(admin.TenantAdminError, match="identity provider"):
        admin.create_tenant(session, FakeOrgs(fail=True), name="Acme", operator=OP)
    assert admin.list_tenants(session) == [] and audits(session, "TENANT_CREATED") == []


@pytest.mark.parametrize("operator", ["", "   ", "a\nb", "x" * 101])
def test_an_unnamed_or_unprintable_operator_is_refused(session: Session, operator: str) -> None:
    with pytest.raises(admin.TenantAdminError, match="operator"):
        admin.create_tenant(session, FakeOrgs(), name="Acme", operator=operator)


def _user(session: Session, tenant_id: uuid.UUID, n: int) -> None:
    session.add(
        User(
            tenant_id=tenant_id,
            keycloak_sub=str(uuid.uuid4()),
            email=f"u{n}@acme.example",
            display_name=f"U{n}",
            portal_roles=["sbam-fde"],
        )
    )
    session.commit()


def test_suspend_queues_every_user_for_the_relay_and_reactivate_does_too(session: Session) -> None:
    made = admin.create_tenant(session, FakeOrgs(), name="Acme", operator=OP)
    other = admin.create_tenant(session, FakeOrgs(), name="Other", operator=OP)
    for n in range(3):
        _user(session, made.id, n)
    _user(session, other.id, 9)
    done = admin.set_status(
        session, tenant_id=made.id, status=TenantStatus.SUSPENDED, operator=OP, reason="unpaid"
    )
    assert done.status == "SUSPENDED"
    pending = {u.email: u.idp_sync_pending_at is not None for u in session.scalars(select(User))}
    assert [pending[f"u{n}@acme.example"] for n in range(3)] == [True] * 3
    assert pending["u9@acme.example"] is False  # another tenant's user is not touched
    [row] = audits(session, "TENANT_SUSPENDED")
    assert row.after and row.after["reason"] == "unpaid" and row.after["users_queued"] == 3
    back = admin.set_status(
        session, tenant_id=made.id, status=TenantStatus.ACTIVE, operator=OP, reason="paid"
    )
    assert back.status == "ACTIVE" and len(audits(session, "TENANT_REACTIVATED")) == 1


def test_repeating_a_status_change_writes_no_second_audit_row(session: Session) -> None:
    made = admin.create_tenant(session, FakeOrgs(), name="Acme", operator=OP)
    for _ in range(2):
        admin.set_status(
            session, tenant_id=made.id, status=TenantStatus.SUSPENDED, operator=OP, reason="x"
        )
    assert len(audits(session, "TENANT_SUSPENDED")) == 1


def test_a_reason_and_a_real_tenant_are_required(session: Session) -> None:
    made = admin.create_tenant(session, FakeOrgs(), name="Acme", operator=OP)
    with pytest.raises(admin.TenantAdminError, match="reason"):
        admin.set_status(
            session, tenant_id=made.id, status=TenantStatus.SUSPENDED, operator=OP, reason=" "
        )
    with pytest.raises(admin.TenantAdminError, match="no such tenant"):
        admin.set_status(
            session, tenant_id=uuid.uuid4(), status=TenantStatus.SUSPENDED, operator=OP, reason="x"
        )


def test_the_first_admin_gets_a_normal_invitation_for_the_new_tenant(session: Session) -> None:
    made = admin.create_tenant(session, FakeOrgs(), name="Acme", operator=OP)
    invitation_id = admin.invite_first_admin(
        session,
        tenant_id=made.id,
        email="Boss@Acme.example",
        operator=OP,
        config=InvitationConfig(),
    )
    row = session.get(Invitation, invitation_id)
    assert row is not None and row.tenant_id == made.id
    assert row.email == "boss@acme.example" and row.roles == ["sbam-admin"]
    assert row.created_by == "operator:manish" and row.state == "PENDING"
    assert session.scalars(select(EmailOutbox)).first() is not None  # the email is queued
    assert Tenant.__tablename__ == "tenants" and datetime.now(UTC)


def test_the_command_line_creates_lists_suspends_and_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from sbam_api.identity import tenant_cli

    url = f"sqlite:///{tmp_path}/t.db"
    engine = create_engine(url, execution_options={"schema_translate_map": {"sbam": None}})
    tables = cast(
        "list[Table]",
        [
            Tenant.__table__,
            User.__table__,
            Invitation.__table__,
            EmailOutbox.__table__,
            AuditLog.__table__,
            TenantEmailPolicy.__table__,
            TenantEmailDomain.__table__,
            PlatformEmailPolicy.__table__,
        ],
    )
    Base.metadata.create_all(engine, tables=tables)
    engine.dispose()
    for key, value in {
        "DATABASE_URL": url,
        "STORAGE_ROOT": str(tmp_path),
        "TEMPORAL_HOST": "127.0.0.1:1",
        "KEYCLOAK_ISSUER": "http://127.0.0.1:1/realms/sbam",
        "KEYCLOAK_AUDIENCE": "sbam-api",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(tenant_cli, "_orgs", lambda: FakeOrgs())
    monkeypatch.setattr(
        "sbam_api.db.session.make_engine",
        lambda u, **kw: create_engine(
            u, execution_options={"schema_translate_map": {"sbam": None}}
        ),
    )
    monkeypatch.setattr(
        tenant_cli,
        "make_engine",
        lambda u, **kw: create_engine(
            u, execution_options={"schema_translate_map": {"sbam": None}}
        ),
    )

    assert tenant_cli.main(["create", "--name", "Acme", "--operator", "me"]) == 0
    out = capsys.readouterr().out
    tenant_id = out.split()[1]
    assert tenant_cli.main(["list"]) == 0 and "Acme" in capsys.readouterr().out
    assert (
        tenant_cli.main(
            ["suspend", "--tenant-id", tenant_id, "--operator", "me", "--reason", "unpaid"]
        )
        == 0
    )
    assert "SUSPENDED" in capsys.readouterr().out
    assert tenant_cli.main(["create", "--name", "acme", "--operator", "me"]) == 2  # duplicate
    assert "refused" in capsys.readouterr().err
