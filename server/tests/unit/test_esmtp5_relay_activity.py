"""E-SMTP.5: the relay's sender and activity, with the real invitation template and a fake SMTP.

`build_sender` renders the row's template and sends it, turning the transport's errors into the
dispatcher's. `relay_email_outbox` skips without a mail server, refuses unsafe settings by variable
name, and otherwise drains the outbox. No network and no Docker: the transport is a stand-in.
"""

import logging
from typing import Any

import pytest
from sbam_api.core.ids import uuid7
from sbam_api.email.dispatch import OutboxMessage, PermanentSendError, TransientSendError
from sbam_api.email.models import EmailOutbox
from sbam_contracts.email_outbox import OutboxState
from sbam_workers import mirror
from sbam_workers.email_relay import relay
from sbam_workers.mail.config import SmtpConfig
from sbam_workers.mail.transport import PermanentSmtpError, SmtpTransport, TransientSmtpError
from test_esmtp5_dispatch import ADDRESS, T1, TOKEN, add, audits, row_of, sessions, sql_null

CONFIG = SmtpConfig("mail.example.test", 587, "noreply@example.test", "SBAM", "starttls")
ACCEPT_URL = f"https://app.example.test/accept?token={TOKEN}"
CONTEXT = {
    "tenant_name": "Acme",
    "inviter_name": "Ada Admin",
    "accept_url": ACCEPT_URL,
    "expires_at": "2026-12-05 12:00 UTC",
    "roles": ["sbam-fde"],
}


class FakeTransport(SmtpTransport):
    """Records what would be sent; raises `error` instead when one is set."""

    def __init__(self, error: Exception | None = None) -> None:
        super().__init__(CONFIG)
        self.error = error
        self.sent: list[dict[str, Any]] = []

    def send(self, *, to: str, subject: str, text: str, html: str | None = None) -> None:
        if self.error is not None:
            raise self.error
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html})


def message(template: str = "invitation", context: dict[str, Any] | None = None) -> OutboxMessage:
    ctx = CONTEXT if context is None else context
    return OutboxMessage(uuid7(), T1, ADDRESS, "You are invited", template, dict(ctx), 1)


class Settings:
    """Stands in for `WorkerSettings` (which needs the whole worker environment)."""

    def __init__(self, sbam_env: str = "development") -> None:
        self.sbam_env = sbam_env


def _smtp_env(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    for name in ("SBAM_SMTP_HOST", "SBAM_SMTP_FROM", "SBAM_SMTP_SECURITY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in values.items():
        monkeypatch.setenv(name, value)


# --- T10..T12: the sender -------------------------------------------------------------------------


def test_esmtp5_t10_the_sender_renders_the_invitation_and_sends_text_and_html() -> None:
    transport = FakeTransport()

    relay.build_sender(transport)(message())

    [sent] = transport.sent
    assert sent["to"] == ADDRESS and sent["subject"] == "You are invited"
    assert ACCEPT_URL in sent["text"] and "Acme" in sent["text"]
    assert sent["html"] and "Acme" in sent["html"]


@pytest.mark.parametrize(
    ("template", "context"),
    [
        ("../../etc/passwd", CONTEXT),  # a name is data, never a path
        ("nope", CONTEXT),
        ("invitation", {"tenant_name": "Acme"}),  # variables missing
        ("invitation", {**CONTEXT, "accept_url": "javascript:alert(1)"}),
    ],
    ids=["traversal", "unknown", "missing-variables", "unsafe-link"],
)
def test_esmtp5_t11_a_template_the_row_cannot_use_is_permanent_and_nothing_is_sent(
    template: str, context: dict[str, Any]
) -> None:
    transport = FakeTransport()

    with pytest.raises(PermanentSendError) as caught:
        relay.build_sender(transport)(message(template, context))

    assert caught.value.error_class == "permanent:template" and transport.sent == []


def test_esmtp5_t12_transport_errors_become_dispatcher_errors_by_kind_and_code() -> None:
    permanent = FakeTransport(PermanentSmtpError("rejected", 550))
    with pytest.raises(PermanentSendError) as caught:
        relay.build_sender(permanent)(message())
    assert caught.value.error_class == "permanent:rejected:550"

    transient = FakeTransport(TransientSmtpError("busy", 421))
    with pytest.raises(TransientSendError) as busy:
        relay.build_sender(transient)(message())
    assert busy.value.error_class == "transient:busy:421"


# --- T13..T14: configuration ----------------------------------------------------------------------


def test_esmtp5_t13_without_a_mail_server_the_activity_does_nothing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _smtp_env(monkeypatch)
    monkeypatch.setattr(relay, "WorkerSettings", Settings)

    def no_database() -> Any:
        raise AssertionError("the outbox must not be touched without a mail server")

    monkeypatch.setattr(mirror, "sessions", no_database)
    with caplog.at_level(logging.INFO):
        result = relay.relay_email_outbox()

    assert result.skipped == "not configured"
    assert "SBAM_SMTP_HOST not set" in caplog.text


def test_esmtp5_t14_unsafe_settings_are_refused_by_variable_name_not_value(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _smtp_env(monkeypatch, SBAM_SMTP_HOST="mailpit", SBAM_SMTP_FROM="noreply@example.test")
    monkeypatch.setattr(relay, "WorkerSettings", lambda: Settings("production"))

    def no_database() -> Any:
        raise AssertionError("the outbox must not be touched with unsafe settings")

    monkeypatch.setattr(mirror, "sessions", no_database)
    with caplog.at_level(logging.INFO):
        result = relay.relay_email_outbox()

    assert result.skipped == "unsafe SMTP settings"
    assert "SBAM_SMTP" in caplog.text and "mailpit" not in caplog.text


# --- T15..T16: the activity drains the outbox -----------------------------------------------------


def _arm(monkeypatch: pytest.MonkeyPatch, transport: FakeTransport, db: Any) -> None:
    monkeypatch.setattr(relay, "WorkerSettings", Settings)
    monkeypatch.setattr(relay, "transport_from", lambda settings: transport)
    monkeypatch.setattr(mirror, "sessions", lambda: db)


def test_esmtp5_t15_the_activity_sends_a_queued_invitation_and_forgets_the_token(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    db, transport = sessions(), FakeTransport()
    _arm(monkeypatch, transport, db)
    outbox_id = add(db, context=dict(CONTEXT), rendered_body=None)

    with caplog.at_level(logging.DEBUG):
        result = relay.relay_email_outbox()

    assert (result.sent, result.retried, result.dead, result.skipped) == (1, 0, 0, None)
    [sent] = transport.sent
    assert sent["to"] == ADDRESS and ACCEPT_URL in sent["text"]
    row = row_of(db, outbox_id)
    assert row.state == OutboxState.SENT and sql_null(db, outbox_id, "context")
    assert TOKEN not in caplog.text and ADDRESS not in caplog.text


def test_esmtp5_t16_a_refused_message_is_dead_and_audited_through_the_activity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = sessions()
    _arm(monkeypatch, FakeTransport(PermanentSmtpError("rejected", 550)), db)
    outbox_id = add(db, context=dict(CONTEXT), rendered_body=None)

    result = relay.relay_email_outbox()

    assert (result.sent, result.retried, result.dead) == (0, 0, 1)
    row: EmailOutbox = row_of(db, outbox_id)
    assert row.state == OutboxState.DEAD and row.last_error == "permanent:rejected:550"
    [audit] = audits(db)
    assert audit.action == "EMAIL_FAILED" and TOKEN not in str(audit.after)


APPROVAL_CODE = "482913"
APPROVAL_CONTEXT = {  # exactly what identity/approval_mail.py queues
    "code": APPROVAL_CODE,
    "target_email": "new.admin@example.test",
    "tenant_name": "Acme",
    "expires_at": "2026-12-12 12:00 UTC",
}


def test_esmtp5_t17_the_approval_code_mail_is_sent_not_dead_and_the_code_is_forgotten(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from sbam_contracts.email_outbox import EmailKind

    db, transport = sessions(), FakeTransport()
    _arm(monkeypatch, transport, db)
    outbox_id = add(
        db,
        kind=EmailKind.ACCOUNT_APPROVAL.value,
        template="account_approval",
        subject="Your SBAM approval code",
        context=dict(APPROVAL_CONTEXT),
        rendered_body=None,
    )

    with caplog.at_level(logging.DEBUG):
        result = relay.relay_email_outbox()

    assert (result.sent, result.retried, result.dead, result.skipped) == (1, 0, 0, None)
    [sent] = transport.sent
    assert APPROVAL_CODE in sent["text"] and APPROVAL_CODE in (sent["html"] or "")
    assert "new.admin@example.test" in sent["text"] and "Acme" in sent["text"]
    row = row_of(db, outbox_id)
    assert row.state == OutboxState.SENT and sql_null(db, outbox_id, "context")
    assert APPROVAL_CODE not in caplog.text
