"""E-SMTP.2 (ADR 0048): the email_outbox and invitations tables.

Constraints that matter for safety and the dispatcher: state/kind CHECKs, the per-tenant idempotency
key, the globally-unique token hash, and that both tables are tenant-owned.
"""

from datetime import timedelta

import pytest
from sbam_api.core.ids import uuid7
from sbam_api.db.base import utcnow
from sbam_api.email.models import EmailOutbox
from sbam_api.invitations.models import Invitation
from sbam_contracts.email_outbox import EmailKind, OutboxState
from sbam_contracts.invitations import InvitationState
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

T1 = uuid7()
T2 = uuid7()


def _sessions() -> sessionmaker[Session]:
    """Fresh in-memory SQLite with the two tables, the `sbam` schema translated away."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        execution_options={"schema_translate_map": {"sbam": None}},
    )
    EmailOutbox.metadata.create_all(
        engine,
        tables=[EmailOutbox.__table__, Invitation.__table__],  # type: ignore[list-item]
    )
    return sessionmaker(engine, expire_on_commit=False)


def _outbox(**over: object) -> EmailOutbox:
    base: dict[str, object] = {
        "tenant_id": T1,
        "kind": EmailKind.INVITATION.value,
        "to_email": "a@example.test",
        "subject": "Welcome",
        "template": "invitation",
        "idempotency_key": "key-1",
    }
    base.update(over)
    return EmailOutbox(**base)


def _invitation(**over: object) -> Invitation:
    base: dict[str, object] = {
        "tenant_id": T1,
        "email": "x@example.test",
        "roles": ["sbam-fde"],
        "token_hash": "a" * 64,
        "expires_at": utcnow() + timedelta(days=7),
    }
    base.update(over)
    return Invitation(**base)


def test_esmtp2_t01_outbox_defaults_and_tenant_owned() -> None:
    sessions = _sessions()
    with sessions() as session:
        session.add(_outbox())
        session.commit()
        row = session.scalar(select(EmailOutbox))
        assert row is not None
        assert row.tenant_id == T1
        assert row.state == OutboxState.PENDING.value
        assert row.attempt_count == 0
        assert row.row_version == 1
        assert row.context is None and row.rendered_body is None  # nulled shape at rest


def test_esmtp2_t02_outbox_bad_state_and_kind_rejected() -> None:
    for bad in (_outbox(state="BOGUS"), _outbox(kind="NEWSLETTER")):
        sessions = _sessions()
        with sessions() as session, pytest.raises(IntegrityError):
            session.add(bad)
            session.commit()


def test_esmtp2_t03_idempotency_key_unique_per_tenant_not_globally() -> None:
    sessions = _sessions()
    with sessions() as session:
        session.add(_outbox(tenant_id=T1, idempotency_key="dup"))
        session.add(_outbox(tenant_id=T2, idempotency_key="dup"))  # other tenant: fine
        session.commit()
    with sessions() as session, pytest.raises(IntegrityError):
        session.add(_outbox(tenant_id=T1, idempotency_key="dup"))
        session.add(_outbox(tenant_id=T1, idempotency_key="dup"))
        session.commit()


def test_esmtp2_t04_invitation_defaults_roles_and_token_hash_unique() -> None:
    sessions = _sessions()
    with sessions() as session:
        session.add(_invitation())
        session.commit()
        row = session.scalar(select(Invitation))
        assert row is not None
        assert row.state == InvitationState.PENDING.value
        assert row.roles == ["sbam-fde"]
        assert row.resend_count == 0
        assert row.accepted_at is None
    with sessions() as session, pytest.raises(IntegrityError):  # token hash is globally unique
        session.add(_invitation(email="other@example.test", token_hash="a" * 64))
        session.add(_invitation(email="third@example.test", token_hash="a" * 64))
        session.commit()


def test_esmtp2_t05_invitation_bad_state_rejected() -> None:
    sessions = _sessions()
    with sessions() as session, pytest.raises(IntegrityError):
        session.add(_invitation(state="NOPE"))
        session.commit()
