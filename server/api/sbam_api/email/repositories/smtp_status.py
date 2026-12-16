"""Development-only operator delivery-health read. Deployed reads use platform authority SQL."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from sbam_api.email.models import EmailOutbox


def development_last_delivery(
    session: Session,
) -> tuple[str, datetime | None, datetime, str | None] | None:
    row = session.execute(
        select(
            EmailOutbox.state, EmailOutbox.sent_at, EmailOutbox.updated_at, EmailOutbox.last_error
        )
        .where(EmailOutbox.state.in_(("SENT", "DEAD")))
        .order_by(EmailOutbox.updated_at.desc())
        .limit(1)
    ).first()
    return None if row is None else (row.state, row.sent_at, row.updated_at, row.last_error)
