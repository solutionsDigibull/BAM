"""#1411: deadlines are independent of polling, cookies and refreshed token issuance."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from sbam_api.identity.session_policy import (
    Activity,
    Binding,
    Decision,
    Denial,
    Lease,
    Limits,
    SessionRole,
    defaults,
    evaluate,
    replacement_is_fresh,
    strictest,
)

START = datetime(2026, 12, 4, tzinfo=UTC)
BINDING = Binding(
    "https://idp.example/realms/bullm", "subject", "sid", "lease", "sbam-fde", "tenant", 1
)
FDE = defaults(SessionRole.FDE)
ADMIN = defaults(SessionRole.ADMIN)
LEASE = Lease(BINDING, START, START, START, FDE)


def check(
    lease: Lease = LEASE,
    *,
    minutes: int = 0,
    binding: Binding = BINDING,
    policies: tuple[Limits, ...] = (FDE,),
    activity: Activity = Activity.BACKGROUND,
) -> Decision:
    return evaluate(
        lease,
        current_binding=binding,
        current_limits=policies,
        now=START + timedelta(minutes=minutes),
        activity=activity,
    )


@pytest.mark.parametrize("activity", list(Activity))
def test_1411_t01_expired_session_cannot_be_resurrected(activity: Activity) -> None:
    result = check(minutes=30, activity=activity)
    assert result.denial == Denial.IDLE
    assert result.activity_at is None
    assert not result.step_up_fresh


def test_1411_t02_background_traffic_never_extends_idle() -> None:
    for minute in range(30):
        result = check(minutes=minute)
        assert result.denial is None
        assert result.activity_at is None
        assert result.expires_at == START + timedelta(minutes=30)
    assert check(minutes=30).denial == Denial.IDLE


@pytest.mark.parametrize("activity", [Activity.HUMAN_COMMAND, Activity.EXPLICIT_CONTINUE])
def test_1411_t03_activity_extends_idle_but_not_absolute(activity: Activity) -> None:
    lease = replace(LEASE, last_activity_at=START + timedelta(hours=11, minutes=50))
    result = check(lease, minutes=715, activity=activity)
    assert result.denial is None
    assert result.activity_at == START + timedelta(minutes=715)
    assert result.expires_at == START + timedelta(hours=12)
    assert check(lease, minutes=720, activity=activity).denial == Denial.ABSOLUTE


@pytest.mark.parametrize(
    "binding",
    [
        replace(BINDING, issuer="https://other.example/realms/bullm"),
        replace(BINDING, subject="other"),
        replace(BINDING, keycloak_sid="other-device"),
        replace(BINDING, lease_id="other-app-session"),
        replace(BINDING, client_id="sbam-admin"),
        replace(BINDING, tenant_id="other"),
        replace(BINDING, tenant_id=None),
        replace(BINDING, grant_version=2),
    ],
)
def test_1411_t04_binding_change_requires_new_authorized_session(binding: Binding) -> None:
    assert check(binding=binding).denial == Denial.BINDING


def test_1411_t05_revoked_and_unassigned_sessions_are_denied() -> None:
    assert check(replace(LEASE, revoked=True)).denial == Denial.REVOKED
    assert check(policies=()).denial == Denial.NO_GRANT


def test_1411_t06_new_privilege_shortens_policy_without_resetting_activity() -> None:
    assert check(minutes=10, policies=(FDE, ADMIN)).denial == Denial.IDLE
    assert check(minutes=9, policies=(FDE, ADMIN)).expires_at == START + timedelta(minutes=10)
    # Removing privilege must not lengthen a previously issued lease.
    assert check(replace(LEASE, limits=ADMIN), minutes=10).denial == Denial.IDLE


def test_1411_t07_refresh_does_not_establish_fresh_authentication() -> None:
    assert check(minutes=4).step_up_fresh
    assert not check(minutes=5).step_up_fresh
    assert not check(minutes=2, policies=(ADMIN,)).step_up_fresh


def test_1411_t08_server_clock_regression_fails_closed() -> None:
    assert check(minutes=-1).denial == Denial.CLOCK
    with pytest.raises(ValueError, match="time zone"):
        evaluate(LEASE, current_binding=BINDING, current_limits=(FDE,), now=datetime(2026, 12, 4))
    with pytest.raises(ValueError, match="ordering"):
        replace(LEASE, authenticated_at=START + timedelta(seconds=1))


def test_1411_t09_role_defaults_and_invalid_configuration() -> None:
    operator = defaults(SessionRole.OPERATOR)
    assert (FDE.idle, FDE.absolute) == (timedelta(minutes=30), timedelta(hours=12))
    assert (ADMIN.idle, ADMIN.absolute) == (timedelta(minutes=10), timedelta(hours=8))
    assert (operator.idle, operator.absolute) == (timedelta(minutes=5), timedelta(hours=4))
    assert strictest((FDE, ADMIN, operator)) == operator
    with pytest.raises(ValueError):
        strictest(())
    for field in ("idle", "absolute", "token", "step_up"):
        with pytest.raises(ValueError):
            replace(FDE, **{field: timedelta(0)})
    with pytest.raises(ValueError):
        replace(BINDING, subject="")
    with pytest.raises(ValueError):
        check(activity=cast(Activity, "heartbeat"))


def test_1411_t10_tabs_and_devices_do_not_share_a_lease() -> None:
    other = replace(
        LEASE, binding=replace(BINDING, keycloak_sid="device-two", lease_id="lease-two")
    )
    assert check(other, binding=other.binding, minutes=29).denial is None
    assert check(replace(LEASE, revoked=True)).denial == Denial.REVOKED
    assert isinstance(other.limits, Limits)


def test_1411_t11_silent_sso_cannot_restart_absolute_authentication_deadline() -> None:
    # A new app cookie/context at hour 12 with old IdP auth_time is already expired.
    lease = replace(
        LEASE,
        created_at=START + timedelta(hours=12),
        last_activity_at=START + timedelta(hours=12),
    )
    result = check(lease, minutes=720, activity=Activity.EXPLICIT_CONTINUE)
    assert result.denial == Denial.ABSOLUTE
    assert result.activity_at is None


@pytest.mark.parametrize("revoked", [False, True])
def test_1411_t12_silent_reenrollment_cannot_reset_idle_or_revocation(revoked: bool) -> None:
    later = START + timedelta(minutes=31)
    candidate = replace(
        LEASE,
        binding=replace(BINDING, lease_id="new-cookie"),
        created_at=later,
        last_activity_at=later,
    )
    assert not replacement_is_fresh(
        replace(LEASE, revoked=revoked), candidate, challenge_started_at=later, now=later
    )
    fresh = replace(candidate, authenticated_at=later)
    assert replacement_is_fresh(LEASE, fresh, challenge_started_at=later, now=later)


def test_1411_t13_step_up_preserves_absolute_anchor() -> None:
    last = START + timedelta(hours=7, minutes=59)
    lease = replace(LEASE, limits=ADMIN, last_activity_at=last, step_up_at=last)
    result = check(lease, minutes=479, policies=(ADMIN,))
    assert result.step_up_fresh
    assert result.expires_at == START + timedelta(hours=8)
    assert check(lease, minutes=480, policies=(ADMIN,)).denial == Denial.ABSOLUTE


def test_1411_t14_background_decision_preserves_cumulative_caps() -> None:
    observed = check(minutes=9, policies=(ADMIN,))
    assert observed.activity_at is None
    tightened = replace(LEASE, limits=observed.effective_limits)
    assert check(tightened, minutes=10, policies=(FDE,)).denial == Denial.IDLE


def test_1411_t15_signed_integer_second_challenge_boundary() -> None:
    challenge = START + timedelta(minutes=31, microseconds=700000)
    signed = challenge.replace(microsecond=0)
    candidate = replace(
        LEASE,
        binding=replace(BINDING, lease_id="new-lease"),
        authenticated_at=signed,
        created_at=challenge,
        last_activity_at=challenge,
    )
    assert replacement_is_fresh(LEASE, candidate, challenge_started_at=challenge, now=challenge)
    stale = replace(candidate, authenticated_at=signed - timedelta(seconds=1))
    assert not replacement_is_fresh(LEASE, stale, challenge_started_at=challenge, now=challenge)
    # Flooring a challenge never permits a ceremony that fails prior-event advancement.
    prior = replace(LEASE, authenticated_at=signed, created_at=signed, last_activity_at=signed)
    assert not replacement_is_fresh(prior, candidate, challenge_started_at=challenge, now=challenge)
    assert not replacement_is_fresh(
        LEASE, candidate, challenge_started_at=challenge, now=challenge - timedelta(microseconds=1)
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("issuer", " "),
        ("subject", "subject\n"),
        ("keycloak_sid", " sid"),
        ("lease_id", "lease\x00"),
        ("client_id", "bad client"),
        ("tenant_id", ""),
        ("tenant_id", " "),
        ("grant_version", True),
        ("grant_version", -1),
    ],
)
def test_1411_t16_invalid_internal_binding_refused(field: str, value: Any) -> None:
    with pytest.raises(ValueError):
        replace(BINDING, **{field: value})


def test_1411_t17_future_authentication_or_activity_has_no_clock_grace() -> None:
    future = START + timedelta(seconds=1)
    candidate = replace(LEASE, created_at=future, authenticated_at=future, last_activity_at=future)
    assert check(candidate).denial == Denial.CLOCK
    assert check(replace(LEASE, step_up_at=future)).denial == Denial.CLOCK
    assert check(replace(LEASE, last_activity_at=future)).denial == Denial.CLOCK
