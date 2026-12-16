"""Pure session decisions for #1411; not registered as authentication enforcement.

An adapter must load and lock authoritative state, supply current grants and a server clock,
then atomically persist a permitted activity update. Browser events are not trusted activity.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum


class SessionRole(StrEnum):
    FDE = "sbam-fde"
    ADMIN = "sbam-admin"
    OPERATOR = "super-admin"
    # Sentinel `required_role` for a joined command any signed-in customer may run: accepted by
    # prepare_customer_session/CustomerAuthorityGuard without the exact FDE/ADMIN membership test
    # (whichever of the two the caller actually holds is used) and without ADMIN's stronger
    # assurance bar. This value is NEVER checked for membership in a token's or the database's role
    # list — it is not a provisionable Keycloak claim, only a request-time `required_role`.
    ANY = "sbam-any"


@dataclass(frozen=True)
class Limits:
    idle: timedelta
    absolute: timedelta
    token: timedelta
    step_up: timedelta

    def __post_init__(self) -> None:
        if not timedelta(0) < self.idle <= self.absolute:
            raise ValueError("idle must be positive and bounded by absolute expiry")
        if not timedelta(minutes=2) <= self.token <= timedelta(minutes=5):
            raise ValueError("access token policy must be between two and five minutes")
        if not timedelta(minutes=2) <= self.step_up <= timedelta(minutes=5):
            raise ValueError("step-up policy must be between two and five minutes")


def defaults(role: SessionRole) -> Limits:
    match role:
        case SessionRole.FDE:
            return Limits(
                timedelta(minutes=30),
                timedelta(hours=12),
                timedelta(minutes=5),
                timedelta(minutes=5),
            )
        case SessionRole.ADMIN:
            return Limits(
                timedelta(minutes=10),
                timedelta(hours=8),
                timedelta(minutes=2),
                timedelta(minutes=2),
            )
        case SessionRole.OPERATOR:
            return Limits(
                timedelta(minutes=5), timedelta(hours=4), timedelta(minutes=2), timedelta(minutes=2)
            )
    raise ValueError("unknown session role")


def strictest(limits: tuple[Limits, ...]) -> Limits:
    if not limits:
        raise ValueError("an authorized session needs a policy")
    return Limits(
        min(p.idle for p in limits),
        min(p.absolute for p in limits),
        min(p.token for p in limits),
        min(p.step_up for p in limits),
    )


class Activity(StrEnum):
    BACKGROUND = "background"
    HUMAN_COMMAND = "human_command"
    EXPLICIT_CONTINUE = "explicit_continue"


@dataclass(frozen=True)
class Binding:
    issuer: str
    subject: str
    keycloak_sid: str
    lease_id: str
    client_id: str
    tenant_id: str | None
    grant_version: int

    def __post_init__(self) -> None:
        if (
            any(
                not isinstance(value, str)
                or not value
                or value != value.strip()
                or any(ord(char) < 33 or ord(char) == 127 for char in value)
                for value in (
                    self.issuer,
                    self.subject,
                    self.keycloak_sid,
                    self.lease_id,
                    self.client_id,
                )
            )
            or (
                self.tenant_id is not None
                and (
                    not isinstance(self.tenant_id, str)
                    or not self.tenant_id
                    or self.tenant_id != self.tenant_id.strip()
                    or any(ord(char) < 33 or ord(char) == 127 for char in self.tenant_id)
                )
            )
            or type(self.grant_version) is not int
            or self.grant_version < 0
        ):
            raise ValueError(
                "session binding requires issuer, subject, session, client and grant version"
            )


def _utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("session timestamps require a time zone")
    return value.astimezone(UTC)


@dataclass(frozen=True)
class Lease:
    binding: Binding
    created_at: datetime
    authenticated_at: datetime
    last_activity_at: datetime
    limits: Limits
    revoked: bool = False
    step_up_at: datetime | None = None

    def __post_init__(self) -> None:
        if not _utc(self.authenticated_at) <= _utc(self.created_at) <= _utc(self.last_activity_at):
            raise ValueError("session timestamp ordering is invalid")
        if self.step_up_at is not None and _utc(self.step_up_at) < _utc(self.authenticated_at):
            raise ValueError("step-up precedes initial authentication")


class Denial(StrEnum):
    REVOKED = "revoked"
    BINDING = "binding_changed"
    NO_GRANT = "no_current_grant"
    CLOCK = "clock_regressed"
    ABSOLUTE = "absolute_expired"
    IDLE = "idle_expired"


@dataclass(frozen=True)
class Decision:
    denial: Denial | None
    expires_at: datetime
    effective_limits: Limits
    activity_at: datetime | None = None
    step_up_fresh: bool = False


def evaluate(
    lease: Lease,
    *,
    current_binding: Binding,
    current_limits: tuple[Limits, ...],
    now: datetime,
    activity: Activity = Activity.BACKGROUND,
) -> Decision:
    """No expired lease is resurrected by activity; reauthentication creates a new lease.

    Current limits come from server-resolved grants, never the requested workspace or a role
    header. Issued limits remain an upper bound even after demotion or configuration changes.
    Freshness alone never authorizes a privileged operation or establishes an assurance level.
    """
    if not isinstance(activity, Activity):
        raise ValueError("unknown activity classification")
    instant = _utc(now)
    policy = strictest((lease.limits, *current_limits))
    expires = min(
        _utc(lease.authenticated_at) + policy.absolute, _utc(lease.last_activity_at) + policy.idle
    )
    denial = None
    if lease.revoked:
        denial = Denial.REVOKED
    elif lease.binding != current_binding:
        denial = Denial.BINDING
    elif not current_limits:
        denial = Denial.NO_GRANT
    elif instant < max(
        _utc(lease.last_activity_at), _utc(lease.step_up_at or lease.authenticated_at)
    ):
        denial = Denial.CLOCK
    elif instant >= _utc(lease.authenticated_at) + policy.absolute:
        denial = Denial.ABSOLUTE
    elif instant >= _utc(lease.last_activity_at) + policy.idle:
        denial = Denial.IDLE
    if denial:
        return Decision(denial, expires, policy)
    touched = instant if activity != Activity.BACKGROUND else None
    if touched is not None:
        expires = min(_utc(lease.authenticated_at) + policy.absolute, touched + policy.idle)
    fresh = instant < _utc(lease.step_up_at or lease.authenticated_at) + policy.step_up
    return Decision(None, expires, policy, touched, fresh)


def replacement_is_fresh(
    previous: Lease, candidate: Lease, *, challenge_started_at: datetime, now: datetime
) -> bool:
    """Timing/binding gate only, after a verified full active-authentication ceremony.

    Adapter must verify nonce, signed auth_time/assurance and live grants, and lock prior
    enrollment/tombstones. New cookies or app IDs cannot bypass lookup by issuer/subject/sid.
    Ordinary step-up updates step_up_at on the existing lease, never its absolute anchor.
    """
    before, after = previous.binding, candidate.binding
    challenge, instant = _utc(challenge_started_at), _utc(now)
    return (
        (before.issuer, before.subject) == (after.issuer, after.subject)
        and before.lease_id != after.lease_id
        and not candidate.revoked
        and candidate.step_up_at is None
        and _utc(previous.created_at) <= challenge <= instant
        and challenge.replace(microsecond=0) <= _utc(candidate.authenticated_at)
        and _utc(candidate.authenticated_at)
        > _utc(previous.step_up_at or previous.authenticated_at)
        and _utc(candidate.authenticated_at) <= _utc(candidate.created_at) <= instant
        and _utc(candidate.last_activity_at) == _utc(candidate.created_at)
    )
