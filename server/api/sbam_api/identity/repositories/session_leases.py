# ruff: noqa: E501
"""Session policy helpers for customer accounts (M6): the pure parts only.

Enforcement itself is the central authority in the database (`db/auth_write_sql.py`, ported by
`identity/repositories/central_authority.py`, driven by `identity/session_gate.py`). The interim
`user_sessions` enforcer that used to live here was retired at the central cutover (migration 0104).
What remains is what the gate needs to ask the database a question: which role limits apply, whether a
request is human activity, and the 401 a denied session answers with.
"""

from sbam_contracts.api import ErrorCode

from sbam_api.core.conventions import ApiError
from sbam_api.identity.session_policy import Activity, Limits, SessionRole, defaults

ROLE_ORDER = (SessionRole.OPERATOR, SessionRole.ADMIN, SessionRole.FDE)  # strictest first
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def session_expired(reason: str) -> ApiError:
    return ApiError(
        401,
        ErrorCode.UNAUTHENTICATED,
        "Session expired",
        f"Your session has ended ({reason}). Sign in again.",
        headers={"WWW-Authenticate": 'Bearer error="invalid_token"', "X-Session-State": "expired"},
    )


def reauth_required() -> ApiError:
    return ApiError(
        401,
        ErrorCode.UNAUTHENTICATED,
        "Recent sign-in required",
        "This action needs a fresh sign-in.",
        headers={"WWW-Authenticate": 'Bearer error="insufficient_user_authentication"'},
    )


def roles_to_policy(roles: frozenset[str]) -> tuple[SessionRole, ...]:
    held = tuple(role for role in ROLE_ORDER if role.value in roles)
    if not held:
        raise session_expired("no session policy for this account")
    return held


def limits_for(
    roles: frozenset[str], overrides: dict[SessionRole, Limits] | None = None
) -> tuple[Limits, ...]:
    return tuple((overrides or {}).get(role) or defaults(role) for role in roles_to_policy(roles))


def classify(method: str, *, explicit_continue: bool = False, background: bool = False) -> Activity:
    """What kind of activity a request is. Safe methods are never activity; the explicit call is."""
    if explicit_continue:
        return Activity.EXPLICIT_CONTINUE
    if background or method.upper() in SAFE_METHODS:
        return Activity.BACKGROUND
    return Activity.HUMAN_COMMAND
