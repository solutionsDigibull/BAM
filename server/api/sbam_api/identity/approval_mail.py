"""Queue the approval code for the actor's own verified mailbox through the durable outbox (ADR
0050).

The code lives only in the queued row's `context` (and the rendered body) until the dispatcher
sends it; `dispatch._forget_secrets` nulls both on SENT and DEAD. Never logged, never audited. The
idempotency key binds the message to the approval, so a retried queue call can never send a second,
different code.
"""

import uuid
from collections.abc import Callable
from datetime import datetime

from pydantic import SecretStr
from sbam_contracts.account_approval import PrivilegedAccountIntent
from sbam_contracts.email_outbox import EmailKind, EmailMessage

from sbam_api.core.clock import aware
from sbam_api.invitations.outbox import enqueue
from sbam_api.invitations.repository import EmailOutboxRepository

SUBJECT = "Your SBAM approval code"
TEMPLATE = "account_approval"


def code_sender(
    repo: EmailOutboxRepository,
    intent: PrivilegedAccountIntent,
    *,
    tenant_name: str,
    created_by: str,
) -> Callable[[uuid.UUID, str, SecretStr, datetime], None]:
    def send(approval_id: uuid.UUID, to: str, code: SecretStr, expires_at: datetime) -> None:
        enqueue(
            repo,
            EmailMessage(
                kind=EmailKind.ACCOUNT_APPROVAL,
                to=to,
                subject=SUBJECT,
                template=TEMPLATE,
                context={
                    "code": code.get_secret_value(),
                    "target_email": intent.target_email,
                    "tenant_name": tenant_name,
                    "expires_at": aware(expires_at).strftime("%Y-%m-%d %H:%M UTC"),
                },
                idempotency_key=f"account-approval:{approval_id}:code",
            ),
            created_by=created_by,
        )

    return send
