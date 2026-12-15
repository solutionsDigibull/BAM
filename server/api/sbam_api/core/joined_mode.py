# ruff: noqa: E501
"""Which execution path a migrated route takes. No identity imports (router import cycle)."""

import hashlib
import hmac
import time
from contextvars import ContextVar
from typing import Any

from sbam_contracts.api import ErrorCode

from sbam_api.core.conventions import ApiError


def runtime_for(app_state: Any) -> Any | None:
    """The mounted joined runtime. In `required` mode a missing runtime REFUSES (503); there is never a
    silent fallback to the legacy path."""
    runtime = getattr(app_state, "joined_commands", None)
    if runtime is None and getattr(app_state, "joined_mode", "off") == "required":
        raise ApiError(503, ErrorCode.SERVICE_UNAVAILABLE, "Customer commands are unavailable.")
    return runtime


# The app lease the BFF forwarded for THIS request (set by `AppLeaseMiddleware`; None when absent).
app_lease_var: ContextVar[str | None] = ContextVar("app_lease", default=None)
APP_LEASE_HEADER = b"x-bam-app-lease"
APP_LEASE_TS_HEADER = b"x-bam-app-lease-ts"
APP_LEASE_SIG_HEADER = b"x-bam-app-lease-sig"
ATTEST_SKEW_SECONDS = 30


def attestation_message(lease: str, method: str, path: str, timestamp: str) -> bytes:
    return f"{lease}\n{method.upper()}\n{path}\n{timestamp}".encode()


def sign_attestation(key: bytes, lease: str, method: str, path: str, timestamp: str) -> str:
    return hmac.new(
        key, attestation_message(lease, method, path, timestamp), hashlib.sha256
    ).hexdigest()


def attestation_valid(
    key: bytes, lease: str, method: str, path: str, timestamp: str, signature: str, now: float
) -> bool:
    try:
        if abs(now - int(timestamp)) > ATTEST_SKEW_SECONDS:
            return False
    except ValueError:
        return False
    return hmac.compare_digest(sign_attestation(key, lease, method, path, timestamp), signature)


class AppLeaseMiddleware:
    """Pure ASGI: remember the BFF-forwarded app lease for the request, never trust it by itself.
    The joined command compares it with the lease its own central authority holds.

    LIMITATION (accepted sign-off wording: "binding check, not BFF attestation"): the lease is a
    per-session binding/consistency check. `POST /auth/app-lease` returns the caller's own lease to any
    authenticated token holder, so equality does NOT prove the request came through the BFF. The
    authorization boundary is the restricted COMMAND login, the SECURITY DEFINER routines, RLS, the
    R0/R1 locks and the database boundary probe; forging the lease buys no privilege."""

    def __init__(self, app: Any, attestation_key: bytes | None = None) -> None:
        self.app = app
        # BFF attestation (FOLLOW-UP-BFF-ATTEST): when a key is configured the lease is honoured ONLY with a
        # fresh HMAC over (lease, method, path, timestamp) made by the BFF; otherwise it is dropped (fail closed).
        self.key = attestation_key

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        value = None
        ts = sig = ""
        for name, raw in scope.get("headers", ()):
            if name == APP_LEASE_HEADER:
                value = raw.decode("latin-1")[:64]
            elif name == APP_LEASE_TS_HEADER:
                ts = raw.decode("latin-1")[:20]
            elif name == APP_LEASE_SIG_HEADER:
                sig = raw.decode("latin-1")[:64]
        if (
            value is not None
            and self.key is not None
            and not attestation_valid(
                self.key,
                value,
                scope.get("method", ""),
                scope.get("raw_path", b"").decode("latin-1") or scope.get("path", ""),
                ts,
                sig,
                time.time(),
            )
        ):
            value = None
        token = app_lease_var.set(value)
        try:
            await self.app(scope, receive, send)
        finally:
            app_lease_var.reset(token)
