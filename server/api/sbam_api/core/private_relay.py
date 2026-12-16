# ruff: noqa: E501
"""The PRIVATE twin of `run_job_activity` for a STANDING relay (C4a, phase-c4-private-notification-authority-contract.md).

A private joined command authorizes a human's live session; a relay has none, so there is no admission, no lease and no
capture. Its authority is the committed fact it works from, inside the tenant fence: the checked-out PRIVATE principal is a
fixed per-tenant LOGIN under the restrictive barrier (RLS), proven by the C0 receipt bound to 'private'
(`bam_auth.assert_private_credential_v1`), and every row it dispatches was appended by an already-authorized fenced
activity (`audit_id`). One short transaction, one commit; anything raised rolls everything back, so a crash re-runs the
whole set (exactly-once comes from the per-(intent, recipient) insert-if-new)."""

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from sbam_api.identity.session_transactions import CustomerContext
from sbam_api.tenancy.credential_receipt import acquire_credential_receipt
from sbam_api.tenancy.principal_sessions import PrincipalPurpose, PrincipalUnavailableError


def run_private_relay[T](
    sessions: Any,
    tenant_id: uuid.UUID,
    fn: Callable[[Session], T],
    *,
    boundary: Callable[[Session, CustomerContext], None] | None = None,
) -> T:
    """`sessions.for_tenant(tenant_id, PrincipalPurpose.PRIVATE)` supplies the pooled PRIVATE root (as `RoutedSessions`)."""
    session: Session = sessions.for_tenant(tenant_id, PrincipalPurpose.PRIVATE)
    try:
        fixed = session.info.get("fixed_principal_binding")
        if fixed is None or fixed.purpose is not PrincipalPurpose.PRIVATE:
            raise PrincipalUnavailableError("private relay credential unavailable")
        session.connection()  # begin the ONE root before C0
        acquire_credential_receipt(session, fixed)
        if boundary is not None:
            boundary(session, CustomerContext("private-relay", str(tenant_id)))
        value = fn(session)
        session.commit()
        return value
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()
