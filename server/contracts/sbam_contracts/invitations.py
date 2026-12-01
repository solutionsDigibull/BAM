"""Account invitations: BAM owns the invitation email and token (ADR 0048, epic E-SMTP).

BAM sends the invitation email itself (it replaces Keycloak's organization-invite mail) carrying a
BAM invitation token. The admin creates an invitation for an address and roles; the recipient
accepts with the raw token, which proves they control the address. These are the API contracts; the
`email_outbox` enqueue shape lives in `email_outbox.py`, and the DB tables in `sbam_api`.

Rules worth knowing
  * The **raw token appears only in the email link** and in `InvitationAccept` (write-only). It is
    never stored in a response: only its hash is persisted long-term (see the DB model). A contract
    test (`RESPONSE_MODELS`) fails on any response property named `token`, `token_hash` or `secret`.
  * `state` is one of `InvitationState`: PENDING until accepted, then ACCEPTED; EXPIRED past its
    TTL; REVOKED when an admin cancels it. Acceptance is single-use and constant-time: an invalid,
    expired, consumed or wrong-tenant token is indistinguishable (404), so a token never enumerates.
  * `email` and `roles` follow the same rules as `identity.UserInvite`: an ASCII RFC 5322 address,
    and roles drawn from `sbam-admin` / `sbam-fde` (never `super-admin`).
  * An invitation belongs to one tenant. Another tenant's invitation looks missing (404, never 403).
"""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sbam_contracts._jsonschema import contract_schema
from sbam_contracts.identity import AssignableRole, Email, _check_roles

# A URL-safe invitation token (e.g. `secrets.token_urlsafe(32)`), carried only in the email link and
# the accept request. High entropy, never persisted in the clear.
TOKEN_PATTERN: Final = r"^[A-Za-z0-9_-]{32,128}$"  # noqa: S105  a regex, not a secret
Token = Annotated[
    str,
    Field(strict=True, pattern=TOKEN_PATTERN, json_schema_extra={"writeOnly": True}),
]

MAX_INVITATIONS: Final = 500


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InvitationState(StrEnum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    EXPIRED = "EXPIRED"
    REVOKED = "REVOKED"


# --- requests -------------------------------------------------------------------------------------


class InvitationCreate(_Request):
    """`POST .../invitations`: invite `email` into the caller's tenant with `roles`."""

    email: Email
    roles: list[AssignableRole]

    _roles = field_validator("roles", mode="before")(_check_roles)


class InvitationAccept(_Request):
    """`POST .../invitations/accept`: the raw token from the email link. Write-only — the only model
    here that carries a token, and it never appears in a response."""

    token: Token


# --- responses (none of them carry the token or its hash) -----------------------------------------


class Invitation(BaseModel):
    """An invitation as the admin sees it. The ETag header carries `row_version`."""

    id: UUID
    email: str
    roles: list[str]
    state: InvitationState
    created_at: datetime
    expires_at: datetime
    last_sent_at: datetime | None
    resend_count: Annotated[int, Field(ge=0)]
    accepted_at: datetime | None
    row_version: Annotated[int, Field(ge=0)]


class InvitationList(BaseModel):
    invitations: list[Invitation] = Field(default_factory=list, max_length=MAX_INVITATIONS)


class InvitationAccepted(BaseModel):
    """What `accept` answers: the final state and where to continue for credential setup. Keycloak
    owns the password/MFA step; `continue_url` is that location, or null when the client decides."""

    state: InvitationState
    continue_url: str | None = None


# The response models whose generated schema may never carry a token or its hash: a contract test
# walks them (mirrors connections.RESPONSE_MODELS).
RESPONSE_MODELS: Final[tuple[type[BaseModel], ...]] = (
    Invitation,
    InvitationList,
    InvitationAccepted,
)


def schemas() -> dict[str, dict[str, Any]]:
    """File stem -> JSON Schema, for the committed files under `schemas/invitations/`."""
    models: dict[str, type[BaseModel]] = {
        "invitation": Invitation,
        "invitation_create": InvitationCreate,
        "invitation_accept": InvitationAccept,
        "invitation_list": InvitationList,
        "invitation_accepted": InvitationAccepted,
    }
    return {stem: contract_schema(m, f"invitations/{stem}") for stem, m in models.items()}
