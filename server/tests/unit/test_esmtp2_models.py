"""E-SMTP.2 (ADR 0048): the email_outbox and invitations tables.

Constraints that matter for safety and the dispatcher: state/kind CHECKs, the per-tenant idempotency
key, the globally-unique token hash, and that both tables are tenant-owned.
"""

from datetime import timedelta
from pathlib import Path

import pytest
from sbam_api.core.ids import uuid7
from sbam_api.db.base import utcnow
from sbam_api.email.models import EmailOutbox
from sbam_api.invitations.models import Invitation
from sbam_contracts.email_outbox import EmailKind, OutboxState
from sbam_contracts.invitations import InvitationState
from sqlalchemy import Table, create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

MIGRATIONS = Path(__file__).parents[2] / "api" / "sbam_api" / "migrations" / "versions"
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


# --- #1277 / F-003: the database enforces one live (PENDING) invitation per (tenant, email) ---


def _hash(n: int) -> str:
    return f"{n:064x}"


def test_1277_t01_two_pending_invitations_for_one_address_in_a_tenant_are_refused() -> None:
    sessions = _sessions()
    with sessions() as session:
        session.add(_invitation(token_hash=_hash(1)))
        session.commit()
    with sessions() as session, pytest.raises(IntegrityError):
        session.add(_invitation(token_hash=_hash(2)))
        session.commit()


def test_1277_t02_only_pending_rows_count_so_a_reinvite_after_the_end_of_one_is_allowed() -> None:
    sessions = _sessions()
    with sessions() as session:
        for n, state in enumerate(("ACCEPTED", "EXPIRED", "REVOKED", "EXPIRED"), start=1):
            session.add(_invitation(token_hash=_hash(n), state=state))
        session.add(_invitation(token_hash=_hash(9)))  # and one PENDING beside them
        session.commit()
        assert session.scalar(select(func.count()).select_from(Invitation)) == 5


def test_1277_t03_another_tenant_or_another_address_may_have_its_own_pending_invitation() -> None:
    sessions = _sessions()
    with sessions() as session:
        session.add(_invitation(token_hash=_hash(1)))
        session.add(_invitation(token_hash=_hash(2), tenant_id=T2))
        session.add(_invitation(token_hash=_hash(3), email="y@example.test"))
        session.commit()


def test_1277_t04_the_index_is_partial_unique_on_the_model_and_in_the_migration() -> None:
    table: Table = Invitation.__table__  # type: ignore[assignment]
    [index] = [i for i in table.indexes if i.name == "uq_invitations_tenant_id_email_pending"]
    assert index.unique and [c.name for c in index.columns] == ["tenant_id", "email"]
    where = index.dialect_options["postgresql"]["where"]
    assert "state = 'PENDING'" in str(where.compile(compile_kwargs={"literal_binds": True}))
    source = (MIGRATIONS / "0077_email_outbox_invitations.py").read_text(encoding="utf-8")
    assert source.count('op.create_index(\n        "uq_invitations_tenant_id_email_pending"') == 1
    assert 'op.drop_index("uq_invitations_tenant_id_email_pending"' in source
    assert "state = 'PENDING'" in source
