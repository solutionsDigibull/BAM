"""Internal first-login proof and staged receipt; never parse these from HTTP JSON.

The owner must verify signature/issuer/audience/client/nonce/PKCE/active ceremony outside
SQL before constructing this result. Shape and time validation here do NOT verify a JWT.
"""

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from sbam_api.core.auth import CurrentUser
from sbam_api.identity.assurance import require_assurance
from sbam_api.identity.session_policy import Binding, SessionRole
from sbam_api.identity.session_transactions import CustomerContext


def _aware(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("verified enrollment server time required")
    return value.astimezone(UTC)


@dataclass(frozen=True)
class FullAuthenticationProof:
    context: CustomerContext
    binding: Binding
    proof_id: UUID
    nonce_digest: str
    authenticated_at: datetime
    challenge_started_at: datetime
    verified_at: datetime
    valid_until: datetime
    source_expires_at: datetime
    user: CurrentUser = field(repr=False)

    def __post_init__(self) -> None:
        authenticated, started, verified, until, source_expiry = (
            _aware(value)
            for value in (
                self.authenticated_at,
                self.challenge_started_at,
                self.verified_at,
                self.valid_until,
                self.source_expires_at,
            )
        )
        if not isinstance(self.user, CurrentUser):
            raise ValueError("verified authentication user required")
        if (
            not isinstance(self.proof_id, UUID)
            or not self.proof_id.int
            or not isinstance(self.nonce_digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", self.nonce_digest)
            or self.context.tenant_id != self.binding.tenant_id
            or self.user.user_id != UUID(self.context.actor_id)
            or self.user.tenant_id != UUID(self.context.tenant_id)
            or self.user.keycloak_sub != self.binding.subject
            or self.user.session_id != self.binding.keycloak_sid
            or self.user.client_id != self.binding.client_id
            or type(self.user.auth_time) is not int
            or self.user.auth_time != int(authenticated.timestamp())
            or not UUID(self.context.tenant_id).int
            or not UUID(self.context.actor_id).int
            or not UUID(self.binding.lease_id).int
            or authenticated.microsecond != 0
            or not started.replace(microsecond=0) <= authenticated <= verified
            or started > verified
            or not timedelta(0) < until - verified <= timedelta(seconds=60)
            or until > source_expiry
        ):
            raise ValueError("verified full authentication binding unavailable")

    @property
    def operation_id(self) -> str:
        return "enroll:" + str(self.proof_id)

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(
            json.dumps(
                {
                    "kind": "first-enrollment-v1",
                    "context": asdict(self.context),
                    "binding": asdict(self.binding),
                    "proof_id": str(self.proof_id),
                    "nonce_digest": self.nonce_digest,
                    "auth_time": _aware(self.authenticated_at).isoformat(),
                    "source_expires_at": _aware(self.source_expires_at).isoformat(),
                    "roles": sorted(self.user.roles),
                    "acr": self.user.acr,
                    "email_verified": self.user.email_verified,
                    "challenge_started_at": _aware(self.challenge_started_at).isoformat(),
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()

    def check_at(self, instant: datetime) -> datetime:
        now = _aware(instant)
        if not _aware(self.verified_at) <= now < _aware(self.valid_until):
            raise ValueError("verified full authentication proof expired")
        require_assurance(self.user, minimum=1, max_age=300, now=now)
        return now

    def assert_role_assurance(self, role: SessionRole, instant: datetime) -> None:
        if role not in (SessionRole.FDE, SessionRole.ADMIN):
            raise ValueError("customer enrollment role unavailable")
        require_assurance(
            self.user, minimum=2 if role == SessionRole.ADMIN else 1, max_age=300, now=instant
        )


class EnrollmentStage(StrEnum):
    STAGED = "staged"
    REPLAY = "replay"


@dataclass(frozen=True)
class EnrollmentReceipt:
    stage: EnrollmentStage
    admission_id: UUID
    lease_id: UUID
    expires_at: datetime
    # This is NOT commit acknowledgement or permission to issue a browser cookie.
