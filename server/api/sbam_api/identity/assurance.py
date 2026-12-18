"""Signed authentication-event guard for the coordinated Keycloak/API rollout (RFC 9470).

Call after current-user and role/tenant/grant authorization. This guard checks the authentication
event only; route enforcement must be enabled with the matching realm/client/BFF flow. It does
not install a route policy or infer assurance from portal roles or a refreshed token's iat.
"""

from datetime import UTC, datetime

from pydantic import TypeAdapter, ValidationError
from sbam_contracts.api import ErrorCode
from sbam_contracts.identity import Email

from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError

_LEVELS = {"1": 1, "2": 2}
# Ordinary authorised access (Admin and FDE alike) needs a verified password sign-in (acr 1). A second factor is
# optional there; privileged operations ask for a fresh acr 2 themselves (require_assurance(minimum=2, max_age=...)).
ORDINARY_ACCESS_ACR = 1
_EMAIL: TypeAdapter[str] = TypeAdapter(Email)
FUTURE_SKEW_SECONDS = 5


def require_assurance(
    user: CurrentUser,
    *,
    minimum: int,
    max_age: int | None = None,
    now: datetime | None = None,
) -> CurrentUser:
    """Only the realm's explicit ACR values count; arbitrary numeric ACRs are not a hierarchy.

    The caller supplies server-owned policy values. max_age is optional for ordinary access;
    privileged approval uses minimum=2 and max_age=300. Token verification populates these fields.
    """
    if type(minimum) is not int or minimum not in (1, 2):
        raise ValueError("unsupported assurance level")
    if max_age is not None and (type(max_age) is not int or not 0 <= max_age <= 86400):
        raise ValueError("unsupported authentication age")
    clock = now or datetime.now(UTC)
    if clock.utcoffset() is None:
        raise ValueError("assurance clock requires a time zone")
    timestamp = clock.timestamp()
    try:
        _EMAIL.validate_python(user.email)
        mailbox = user.email_verified is True
    except ValidationError:
        mailbox = False
    fresh = user.auth_time is None or user.auth_time <= timestamp + FUTURE_SKEW_SECONDS
    if max_age is not None:
        fresh = fresh and user.auth_time is not None and timestamp - user.auth_time <= max_age
    if (
        _LEVELS.get(user.acr or "", 0) >= minimum
        and user.session_id is not None
        and bool(user.session_id.strip())
        and mailbox
        and fresh
    ):
        return user
    challenge = f'Bearer error="insufficient_user_authentication", acr_values="{minimum}"'
    if max_age is not None:
        challenge += f', max_age="{max_age}"'
    raise ApiError(
        401,
        ErrorCode.UNAUTHENTICATED,
        "Sign-in verification required",
        headers={"WWW-Authenticate": challenge},
    )
