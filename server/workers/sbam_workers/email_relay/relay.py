"""`RelayEmailOutbox` (E-SMTP.5, ADR 0048): send the emails the API queued.

A Temporal Schedule (every 30 seconds, created or converged by an ingest worker on start, like the
IdP-sync and approval relays) runs one activity that drains `email_outbox` through the API-layer
`drain_outbox`. The activity builds the sender from `SBAM_SMTP_*`: it renders the row's template in
the sandbox (`mail.templates`) and sends over the SMTP transport (`mail.transport`), and it turns
the transport's errors into the dispatcher's `Transient`/`PermanentSendError`.

Without `SBAM_SMTP_HOST` the activity does nothing and says so in the log: the messages wait in the
outbox for a worker that has a mail server. Settings that are unsafe for a deployed environment (a
development mail catcher, no encryption, no credentials) are refused the same way, naming the
variables and never their values. Retries, dead letters, the audit row and the masking of every log
line are the dispatcher's (`sbam_api.email.dispatch`).

The workflow is deterministic: it only calls the activity. The queue is `sbam-ingest`, so that
worker needs the `SBAM_SMTP_*` variables (compose, #1266).
"""

import logging
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from temporalio import activity, workflow
from temporalio.client import Client, Schedule
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from pydantic import BaseModel
    from sbam_api.email.dispatch import (
        OutboxMessage,
        PermanentSendError,
        Sender,
        TransientSendError,
        drain_outbox,
    )
    from sbam_api.email.smtp_status import publish as publish_mail_status
    from sbam_contracts.mail_status import MailConfigurationSnapshot
    from sbam_contracts.runs import TaskQueue

    from sbam_workers import mirror
    from sbam_workers.mail.config import SmtpConfigError, load_smtp_config
    from sbam_workers.mail.templates import EmailTemplateError, render_email
    from sbam_workers.mail.transport import (
        PermanentSmtpError,
        SmtpTransport,
        TransientSmtpError,
    )
    from sbam_workers.registry import activity_for, startup_for, workflow_for
    from sbam_workers.schedules import ensure_schedule, interval_schedule
    from sbam_workers.settings import WorkerSettings

RELAY_WORKFLOW = "RelayEmailOutbox"
RELAY_SCHEDULE_ID = "relay-email-outbox"
RELAY_EVERY = timedelta(seconds=30)
NOT_DEPLOYED = frozenset({"development", "test", "ci"})  # SBAM_ENV values that allow a dev mailer
log = logging.getLogger("sbam_workers.email_relay")


class RelayResult(BaseModel):
    sent: int = 0
    retried: int = 0
    dead: int = 0
    skipped: str | None = None


def build_sender(transport: SmtpTransport, *, templates_root: Path | None = None) -> Sender:
    """The dispatcher's `send`: render the row's template, send it, name failures by class only."""

    def send(message: OutboxMessage) -> None:
        try:
            rendered = render_email(message.template, message.context, root=templates_root)
        except EmailTemplateError:
            raise PermanentSendError("template") from None  # the row's data is wrong: no retry
        try:
            transport.send(
                to=message.to_email,
                subject=message.subject,
                text=rendered.text,
                html=rendered.html,
            )
        except PermanentSmtpError as exc:
            raise PermanentSendError(exc.kind, exc.code) from None
        except TransientSmtpError as exc:
            raise TransientSendError(exc.kind, exc.code) from None

    return send


def transport_from(settings: WorkerSettings) -> SmtpTransport | None:
    """The SMTP transport, or None when no mail server is configured. Raises `SmtpConfigError`
    for settings that are unsafe in this environment."""
    config = None
    try:
        config = load_smtp_config(os.environ, deployed=settings.sbam_env not in NOT_DEPLOYED)
    finally:
        # Only allowlisted booleans; invalid settings publish configured=False before refusal.
        # An advisory write failure cannot stop delivery or disclose configuration values.
        if path := os.environ.get("SBAM_SMTP_STATUS_PATH"):
            try:
                publish_mail_status(
                    Path(path),
                    MailConfigurationSnapshot(
                        host_set=bool(os.environ.get("SBAM_SMTP_HOST", "").strip()),
                        from_set=bool(os.environ.get("SBAM_SMTP_FROM", "").strip()),
                        configured=config is not None,
                        observed_at=datetime.now(UTC),
                    ),
                )
            except (OSError, ValueError):
                log.warning("SMTP configuration status publication unavailable")
    return None if config is None else SmtpTransport(config)


@activity_for(TaskQueue.INGEST)
@activity.defn(name="relay_email_outbox")
def relay_email_outbox() -> RelayResult:
    settings = WorkerSettings()  # type: ignore[call-arg]
    try:
        transport = transport_from(settings)
    except SmtpConfigError as exc:  # names variables, never values
        log.error("email not relayed: unsafe SMTP settings: %s", exc)
        return RelayResult(skipped="unsafe SMTP settings")
    if transport is None:
        log.info("email not relayed: SBAM_SMTP_HOST not set")
        return RelayResult(skipped="not configured")
    drained = drain_outbox(mirror.sessions(), build_sender(transport))
    if drained.total:
        log.info(
            "email relayed: sent=%s retried=%s dead=%s",
            drained.sent,
            drained.retried,
            drained.dead,
        )
    return RelayResult(sent=drained.sent, retried=drained.retried, dead=drained.dead)


@workflow_for(TaskQueue.INGEST)
@workflow.defn(name=RELAY_WORKFLOW)
class RelayEmailOutbox:
    @workflow.run
    async def run(self) -> RelayResult:
        result: RelayResult = await workflow.execute_activity(
            relay_email_outbox,
            start_to_close_timeout=timedelta(minutes=10),  # the lease (15 min) outlives it
            retry_policy=RetryPolicy(maximum_attempts=2, initial_interval=timedelta(seconds=5)),
        )
        return result  # a message that failed is retried by the dispatcher's backoff, not here


def relay_schedule() -> Schedule:
    return interval_schedule(RELAY_WORKFLOW, RELAY_SCHEDULE_ID, TaskQueue.INGEST.value, RELAY_EVERY)


@startup_for(TaskQueue.INGEST)
async def ensure_relay_schedule(client: Client) -> None:
    """Create the schedule, or bring an existing one back to this definition (idempotent)."""
    wanted = relay_schedule()
    if await ensure_schedule(client, RELAY_SCHEDULE_ID, wanted):
        log.info("created schedule %s (every %s)", RELAY_SCHEDULE_ID, RELAY_EVERY)
