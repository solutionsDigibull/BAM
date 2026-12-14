"""Invitation limits, from the environment (ADR 0048, E-SMTP.3). Safe defaults; nothing secret."""

import os
from collections.abc import Mapping
from dataclasses import dataclass

DAY_SECONDS = 24 * 60 * 60


def _positive(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number") from None
    if value < 1:
        raise ValueError(f"{name} must be at least 1")
    return value


@dataclass(frozen=True)
class InvitationConfig:
    ttl_seconds: int = 7 * DAY_SECONDS  # SBAM_INVITATION_TTL_SECONDS
    resend_cooldown_seconds: int = 60  # SBAM_INVITATION_RESEND_COOLDOWN_SECONDS
    resend_max_per_day: int = 5  # SBAM_INVITATION_RESEND_MAX_PER_DAY
    create_per_hour: int = 20  # SBAM_INVITATION_CREATE_PER_HOUR, per admin
    accept_per_minute: int = 120  # SBAM_INVITATION_ACCEPT_PER_MINUTE, per source IP
    # Where the email link points: the portal page that posts the token to /invitations/accept.
    accept_url_base: str = "http://localhost:3000/accept-invitation"  # SBAM_INVITATION_ACCEPT_URL
    # Membership invitations (an existing account joins another tenant): accepted while signed in.
    membership_accept_url_base: str = (
        "http://localhost:3000/accept-membership"  # SBAM_MEMBERSHIP_ACCEPT_URL
    )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "InvitationConfig":
        env = os.environ if env is None else env
        base = (env.get("SBAM_INVITATION_ACCEPT_URL") or "").strip() or cls.accept_url_base
        return cls(
            ttl_seconds=_positive(env, "SBAM_INVITATION_TTL_SECONDS", 7 * DAY_SECONDS),
            resend_cooldown_seconds=_positive(env, "SBAM_INVITATION_RESEND_COOLDOWN_SECONDS", 60),
            resend_max_per_day=_positive(env, "SBAM_INVITATION_RESEND_MAX_PER_DAY", 5),
            create_per_hour=_positive(env, "SBAM_INVITATION_CREATE_PER_HOUR", 20),
            accept_per_minute=_positive(env, "SBAM_INVITATION_ACCEPT_PER_MINUTE", 120),
            accept_url_base=base,
            membership_accept_url_base=(env.get("SBAM_MEMBERSHIP_ACCEPT_URL") or "").strip()
            or cls.membership_accept_url_base,
        )
