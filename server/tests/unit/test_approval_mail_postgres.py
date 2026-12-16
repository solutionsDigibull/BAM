# ruff: noqa: E501
"""ACCOUNT_APPROVAL through the durable outbox on real PostgreSQL (migration 0109): the kind is accepted, the code is
queued once per approval, and the dispatcher's SENT/DEAD path purges it from `context` AND `rendered_body`.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from invitation_execution import NOW, World
from sbam_api.email.dispatch import _end_sent
from sbam_api.email.models import EmailOutbox
from sbam_api.identity.approval_mail import code_sender
from sbam_api.identity.approval_otp import ApprovalKeyring
from sbam_api.identity.approval_service import ApprovalActor, Outcome, request_intent
from sbam_api.invitations.repository import EmailOutboxRepository
from sbam_contracts.account_approval import PrivilegedAccountIntent
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import NullPool
from test_project_tenant_root_postgres import migrate

pytest_plugins = ("test_project_tenant_root_postgres",)
KEYS = ApprovalKeyring({1: b"\x01" * 32}, active=1)


@pytest.fixture
def world(root_db: str, tmp_path: Path) -> Iterator[World]:
    migrate(root_db, "upgrade", "head")
    engine = create_engine(
        root_db.replace("postgresql://", "postgresql+psycopg://", 1), poolclass=NullPool
    )
    w = World(tmp_path / "unused.sqlite", engine=engine)
    yield w
    engine.dispose()


def _issue(w: World) -> tuple[uuid.UUID, str]:
    intent = PrivilegedAccountIntent(
        purpose="CREATE",
        target_email="new.admin@example.test",
        target_role="sbam-admin",
        tenant_id=w.ctx.tenant_id,
    )
    actor = ApprovalActor(w.actor, str(w.actor), "sid-1", "admin@example.test", w.ctx.tenant_id)
    with w.sessions() as s:
        send = code_sender(
            EmailOutboxRepository(s, w.ctx),
            intent,
            tenant_name="Synthetic",
            created_by=str(w.actor),
        )
        res = request_intent(s, actor, intent, KEYS, NOW, idempotency_key="idem-0001", send=send)
        s.commit()
    assert res.outcome is Outcome.ISSUED and res.approval_id is not None
    with w.sessions() as s:
        row = s.scalars(select(EmailOutbox).where(EmailOutbox.kind == "ACCOUNT_APPROVAL")).one()
        assert row.context is not None
        return res.approval_id, str(row.context["code"])


def test_mail01_the_code_is_queued_once_to_the_actors_mailbox_with_a_stable_key(
    world: World,
) -> None:
    approval, code = _issue(world)
    with world.sessions() as s:
        row = s.scalars(select(EmailOutbox)).one()
        assert row.context is not None
        assert (row.kind, row.to_email, row.template, row.state) == (
            "ACCOUNT_APPROVAL",
            "admin@example.test",
            "account_approval",
            "PENDING",
        )
        assert (
            row.idempotency_key == f"account-approval:{approval}:code"
            and len(code) == 6
            and code.isdigit()
        )
        assert (
            row.context["target_email"] == "new.admin@example.test"
            and row.tenant_id == world.ctx.tenant_id
        )


def test_mail02_sent_purges_the_code_from_context_and_body(world: World) -> None:
    _issue(world)
    with world.sessions() as s:
        row = s.scalars(select(EmailOutbox)).one()
        assert row.context is not None
        row.rendered_body = "Your SBAM approval code: 123456"
        s.flush()
        _end_sent(row, datetime.now(UTC))
        s.commit()
        raw = s.execute(
            text("SELECT context IS NULL, rendered_body IS NULL, state FROM sbam.email_outbox")
        ).one()
    assert tuple(raw) == (True, True, "SENT")


def test_mail03_an_unknown_kind_is_still_refused_by_the_database(world: World) -> None:
    _issue(world)
    with world.sessions() as s, pytest.raises(IntegrityError):
        s.execute(text("UPDATE sbam.email_outbox SET kind='SOMETHING_ELSE'"))


def test_mail04_the_migration_downgrades_and_reupgrades(root_db: str) -> None:
    migrate(root_db, "upgrade", "head")
    migrate(root_db, "downgrade", "0109_platform_operations")
    migrate(root_db, "upgrade", "head")
