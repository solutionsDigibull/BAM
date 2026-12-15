"""Audit R8: the operator erases a deactivated member; the shared account survives elsewhere."""

import uuid
from datetime import datetime
from typing import cast

import pytest
from sbam_api.audit.models import AuditLog
from sbam_api.db.base import Base
from sbam_api.email.models import EmailOutbox
from sbam_api.identity import erasure
from sbam_api.identity.models import Tenant, User
from sbam_api.identity.tenant_admin import TenantAdminError
from sbam_api.invitations.models import Invitation
from sbam_api.projects.models import Project, ProjectMember
from sbam_contracts.email_outbox import EmailKind
from sqlalchemy import Table, create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

OP = "manish"
EMAIL = "Jane.Doe@acme.example"


class Accounts:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.deleted: list[str] = []

    def delete_account(self, keycloak_sub: str) -> bool:
        if self.fail:
            raise RuntimeError("idp down")
        self.deleted.append(keycloak_sub)
        return True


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
            m.__table__
            for m in (Tenant, User, Invitation, EmailOutbox, AuditLog, Project, ProjectMember)
        ],
    )
    Base.metadata.create_all(engine, tables=tables)
    return sessionmaker(engine, expire_on_commit=False)()


def tenant(session: Session, name: str) -> uuid.UUID:
    t = Tenant(name=name)
    session.add(t)
    session.commit()
    return t.id


def member(session: Session, tenant_id: uuid.UUID, sub: str, status: str = "DEACTIVATED") -> User:
    u = User(
        tenant_id=tenant_id,
        keycloak_sub=sub,
        email=EMAIL,
        display_name="Jane Doe",
        portal_roles=["sbam-fde"],
        status=status,
        last_session_id="sid-1",
    )
    session.add(u)
    session.commit()
    return u


def seed_traces(session: Session, tenant_id: uuid.UUID) -> None:
    session.add(
        Invitation(
            tenant_id=tenant_id,
            email=EMAIL.lower(),
            roles=["sbam-fde"],
            state="ACCEPTED",
            token_hash="h",  # noqa: S106 - a synthetic hash
            expires_at=datetime(2030, 1, 1),
        )
    )
    session.add(
        EmailOutbox(
            tenant_id=tenant_id,
            kind=EmailKind.INVITATION.value,
            to_email=EMAIL,
            subject="Hello Jane",
            template="invitation",
            context={"x": "y"},
            rendered_body="body",
            state="SENT",
            idempotency_key=f"k-{uuid.uuid4()}",
        )
    )
    session.commit()


def test_a_sole_membership_is_erased_and_the_account_deleted(session: Session) -> None:
    t = tenant(session, "Acme")
    u = member(session, t, "sub-1")
    seed_traces(session, t)
    acc = Accounts()
    out = erasure.erase_user(session, acc, tenant_id=t, user_id=u.id, operator=OP, reason="request")
    assert acc.deleted == ["sub-1"] and out.account_deleted
    row = session.get(User, u.id)
    assert row is not None
    assert row.email == f"erased+{u.id}@erased.invalid" and row.display_name == "Erased user"
    assert row.keycloak_sub == f"erased:{u.id}" and row.portal_roles == []
    assert row.last_session_id is None and row.deleted_at is not None
    inv = session.scalars(select(Invitation)).one()
    mail = session.scalars(select(EmailOutbox)).one()
    assert "acme.example" not in inv.email and "acme.example" not in mail.to_email
    assert mail.subject == "[erased]" and mail.rendered_body is None and mail.context is None
    [audit] = session.scalars(select(AuditLog).where(AuditLog.action == "USER_ERASED"))
    assert "acme.example" not in str(audit.after) and "Jane" not in str(audit.after)
    assert audit.actor_id == "operator:manish"


def test_a_legal_held_outbox_row_is_never_scrubbed_by_erasure(session: Session) -> None:
    """The erasure contract: a legal hold overrides erasure (and retention). The held row keeps its
    content."""
    t = tenant(session, "Acme")
    u = member(session, t, "sub-1")
    seed_traces(session, t)
    held = EmailOutbox(
        tenant_id=t, kind=EmailKind.INVITATION.value, to_email=EMAIL, subject="Held", template="invitation",  # noqa: E501
        context={"x": "y"}, rendered_body="held body", state="SENT", legal_hold=True,
        idempotency_key=f"k-{uuid.uuid4()}",
    )  # fmt: skip
    session.add(held)
    session.commit()
    erasure.erase_user(
        session, Accounts(), tenant_id=t, user_id=u.id, operator=OP, reason="request"
    )
    kept = session.get(EmailOutbox, held.id)
    assert (
        kept is not None
        and kept.to_email == EMAIL
        and kept.subject == "Held"
        and kept.rendered_body == "held body"
    )
    assert kept.deleted_at is None
    others = [m for m in session.scalars(select(EmailOutbox)) if m.id != held.id]
    assert others and all(
        m.subject == "[erased]" for m in others
    )  # every unheld row is still scrubbed


def test_an_account_with_another_tenant_is_kept(session: Session) -> None:
    a, b = tenant(session, "A"), tenant(session, "B")
    u = member(session, a, "sub-2")
    member(session, b, "sub-2", status="ACTIVE")
    acc = Accounts()
    out = erasure.erase_user(session, acc, tenant_id=a, user_id=u.id, operator=OP, reason="request")
    assert acc.deleted == [] and not out.account_deleted
    other = session.scalars(select(User).where(User.tenant_id == b)).one()
    assert other.email == EMAIL and other.keycloak_sub == "sub-2"  # the other tenant is untouched


def test_an_active_member_must_be_deactivated_first(session: Session) -> None:
    t = tenant(session, "Acme")
    u = member(session, t, "sub-3", status="ACTIVE")
    with pytest.raises(TenantAdminError, match="deactivate"):
        erasure.erase_user(session, Accounts(), tenant_id=t, user_id=u.id, operator=OP, reason="r")
    row = session.get(User, u.id)
    assert row is not None and row.email == EMAIL


def test_nothing_is_erased_when_the_identity_provider_fails(session: Session) -> None:
    t = tenant(session, "Acme")
    u = member(session, t, "sub-4")
    seed_traces(session, t)
    with pytest.raises(RuntimeError):
        erasure.erase_user(
            session, Accounts(fail=True), tenant_id=t, user_id=u.id, operator=OP, reason="r"
        )
    session.rollback()
    row = session.get(User, u.id)
    assert row is not None and row.email == EMAIL and row.deleted_at is None
    assert session.scalars(select(EmailOutbox)).one().to_email == EMAIL
    assert not list(session.scalars(select(AuditLog)))


def test_a_second_erasure_is_refused_and_the_tenant_must_match(session: Session) -> None:
    a, b = tenant(session, "A"), tenant(session, "B")
    u = member(session, a, "sub-5")
    erasure.erase_user(session, Accounts(), tenant_id=a, user_id=u.id, operator=OP, reason="r")
    with pytest.raises(TenantAdminError, match="already erased"):
        erasure.erase_user(session, Accounts(), tenant_id=a, user_id=u.id, operator=OP, reason="r")
    with pytest.raises(TenantAdminError, match="no such user"):
        erasure.erase_user(session, Accounts(), tenant_id=b, user_id=u.id, operator=OP, reason="r")
    with pytest.raises(TenantAdminError, match="reason"):
        erasure.erase_user(session, Accounts(), tenant_id=a, user_id=u.id, operator=OP, reason=" ")
