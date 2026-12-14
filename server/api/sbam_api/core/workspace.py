"""Workspace selection (one account, several tenants).

Keycloak proves WHO the account is. BAM decides which workspaces it may enter and in which roles:
the candidate list comes from BAM's own membership rows (never the token's tenant claim list), and
the caller-supplied tenant id is only a request to select, never proof. A selection is validated
server-side under the target tenant's own principal (`UserDirectory.sync`: ACTIVE tenant, the
subject's ACTIVE membership row, role grants) and then issued as a short-lived SERVER-SIGNED context
bound to the verified session id and subject. Every later request presents that context; the API
re-validates the membership on each request exactly as for any tenant request, so a revoked grant
ends the context immediately (the signature only says "the server selected this once").

Context claims carry no authority of their own: they name a tenant and the tenant-local user id.
Roles are never read from them: `effective_roles` still intersects the token's portal roles with
what the DATABASE grants in THAT tenant, so admin in tenant A is not admin in tenant B.
"""

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Final, Protocol

CONTEXT_HEADER: Final = "x-bam-workspace"
EXPECTED_HEADER: Final = "x-bam-workspace-id"  # the tenant the UI believes it is in (stale check)
MAX_TOKEN_CHARS: Final = 768
DEFAULT_TTL_SECONDS: Final = 600
_DOMAIN: Final = b"bam-workspace-context-v1."


@dataclass(frozen=True)
class Workspace:
    """A candidate membership: metadata only, never an authorization decision."""

    tenant_id: uuid.UUID
    tenant_name: str
    user_id: uuid.UUID
    roles: frozenset[str]
    status: str


@dataclass(frozen=True)
class ContextClaim:
    sid: str
    subject: str
    tenant_id: uuid.UUID
    user_id: uuid.UUID
    cid: str
    expires_at: int


class WorkspaceDirectory(Protocol):
    def memberships(self, subject: str) -> Sequence[Workspace]: ...


class NoWorkspaces:
    def memberships(self, subject: str) -> Sequence[Workspace]:
        return ()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class WorkspaceSigner:
    def __init__(
        self,
        key: bytes,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if len(key) < 32:
            raise ValueError("workspace context key must be at least 32 bytes")
        if not 30 <= ttl_seconds <= 3600:
            raise ValueError("workspace context lifetime out of range")
        self._key, self.ttl, self._clock = key, ttl_seconds, clock

    def _mac(self, payload: bytes) -> bytes:
        return hmac.new(self._key, _DOMAIN + payload, hashlib.sha256).digest()

    def mint(self, *, sid: str, subject: str, tenant_id: uuid.UUID, user_id: uuid.UUID) -> str:
        body: dict[str, Any] = {
            "v": 1,
            "sid": sid,
            "sub": subject,
            "tid": str(tenant_id),
            "uid": str(user_id),
            "cid": secrets.token_hex(8),
            "exp": int(self._clock()) + self.ttl,
        }
        payload = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
        return f"{_b64(payload)}.{_b64(self._mac(payload))}"

    def verify(self, token: str) -> ContextClaim | None:
        """The claim of a genuine, unexpired context, else None (one outcome: never says why)."""
        try:
            if not 0 < len(token) <= MAX_TOKEN_CHARS or token.count(".") != 1:
                return None
            payload_text, mac_text = token.split(".")
            payload, mac = _unb64(payload_text), _unb64(mac_text)
            if not hmac.compare_digest(mac, self._mac(payload)):
                return None
            body = json.loads(payload)
            if body.get("v") != 1 or not isinstance(body.get("exp"), int):
                return None
            if body["exp"] <= self._clock():
                return None
            sid, sub, cid = body["sid"], body["sub"], body["cid"]
            if not all(isinstance(v, str) and v for v in (sid, sub, cid)):
                return None
            return ContextClaim(
                sid=sid,
                subject=sub,
                tenant_id=uuid.UUID(body["tid"]),
                user_id=uuid.UUID(body["uid"]),
                cid=cid,
                expires_at=body["exp"],
            )
        except (ValueError, TypeError, KeyError, UnicodeError):
            return None


def decide(workspaces: Sequence[Workspace]) -> str:
    """The post-login rule: none -> deny, exactly one -> automatic, several -> picker."""
    return "deny" if not workspaces else "auto" if len(workspaces) == 1 else "pick"
