"""The `invitations` table: BAM-owned account invitations (ADR 0048, E-SMTP.2).

One row per invitation into a tenant. The raw token is **never stored** — only its SHA-256 hash
(`token_hash`), looked up in constant time on accept (the token is the capability, so the lookup is
by hash alone, not tenant-scoped by the anonymous caller). `state` is PENDING until accepted (then
ACCEPTED), EXPIRED past `expires_at`, or REVOKED by an admin. At most one live (PENDING) invitation
exists per address per tenant: a partial unique index makes the database enforce it (two concurrent
creates cannot both insert), while a re-invite after expiry/revocation/acceptance stays allowed
because only PENDING rows are in the index. The service reports the violation as "already invited".
"""

from datetime import datetime

from sbam_contracts.invitations import InvitationState
from sqlalchemy import JSON, Boolean, DateTime, Index, Integer, String, false
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from sbam_api.db.base import Base, TenantOwned, status_check


class Invitation(TenantOwned, Base):
    __tablename__ = "invitations"
    __table_args__ = (status_check(InvitationState, "state"),)

    email: Mapped[str] = mapped_column(String(254))
    roles: Mapped[list[str]] = mapped_column(
        ARRAY(String(40)).with_variant(JSON(), "sqlite"), default=list
    )
    # True: invites an EXISTING account to join this tenant (accepted only by that signed-in
    # account); False: the original account-creation invitation (anonymous token accept).
    membership: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    state: Mapped[str] = mapped_column(String(20), default=InvitationState.PENDING.value)
    # SHA-256 hex of the raw token (the raw token lives only in the link + the accept request).
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resend_count: Mapped[int] = mapped_column(Integer, default=0)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# One live invitation per address per tenant (F-003, #1277). `email` is stored normalized
# (lower-cased) by the service, so the index compares the stored value. Only PENDING rows count.
_LIVE = Invitation.state == InvitationState.PENDING.value
Index(
    "uq_invitations_tenant_id_email_pending",
    Invitation.tenant_id,
    Invitation.email,
    unique=True,
    postgresql_where=_LIVE,
    sqlite_where=_LIVE,
)
# Listing by tenant filtered on state, and the service's "is there a live invite for this address?"
Index("ix_invitations_tenant_id_state", Invitation.tenant_id, Invitation.state)
Index("ix_invitations_tenant_id_email", Invitation.tenant_id, Invitation.email)
