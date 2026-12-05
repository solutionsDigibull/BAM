"""Server-authoritative session enforcement over SQLite (pure policy; PG proof is separate)."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sbam_api.core.conventions import ApiError
from sbam_api.db.session import make_engine, make_sessionmaker
from sbam_api.identity.models import Tenant, User, UserSession
from sbam_api.identity.repositories.session_leases import (
    SessionEnforcer,
    classify,
    limits_for,
)
from sbam_api.identity.session_policy import Activity, Limits, SessionRole
from sqlalchemy import StaticPool, select
from sqlalchemy.orm import Session

TENANT, USER = uuid.uuid4(), uuid.uuid4()
ISSUER = "https://kc.example/realms/sbam"
SID = "sid-1"
T0 = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now += timedelta(**kw)


@pytest.fixture
def world() -> tuple[Session, Clock, SessionEnforcer]:
    engine = make_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    ).execution_options(schema_translate_map={"sbam": None})
    tables = [Tenant.__table__, User.__table__, UserSession.__table__]
    Tenant.metadata.create_all(engine, tables=tables)  # type: ignore[arg-type]
    session = make_sessionmaker(engine)()
    session.add(Tenant(id=TENANT, name="T", status="ACTIVE"))
    session.add(
        User(
            id=USER,
            tenant_id=TENANT,
            keycloak_sub=str(USER),
            portal_roles=["sbam-admin"],
            status="ACTIVE",
        )
    )
    session.commit()
    clock = Clock()
    return session, clock, SessionEnforcer(ISSUER, clock=clock)


def admit(
    world: tuple[Session, Clock, SessionEnforcer],
    *,
    activity: Activity = Activity.BACKGROUND,
    roles: frozenset[str] = frozenset({"sbam-admin"}),
    sid: str = SID,
    auth_time: datetime | None = None,
) -> object:
    session, clock, enforcer = world
    return enforcer.admit(
        session,
        tenant_id=TENANT,
        subject=str(USER),
        sid=sid,
        client_id="sbam-admin",
        roles=roles,
        auth_time=int((auth_time or clock.now).timestamp()),
        issued_at=None,
        activity=activity,
    )


def test_session_t01_polling_never_extends_an_admin_session_but_a_command_does(world) -> None:  # type: ignore[no-untyped-def]
    _, clock, _ = world
    admit(world)  # enrolled at T0, admin idle limit = 10 minutes
    for _ in range(9):  # nine minutes of background polling every minute
        clock.advance(minutes=1)
        admit(world, activity=Activity.BACKGROUND)
    clock.advance(minutes=1, seconds=1)
    with pytest.raises(ApiError) as caught:
        admit(world, activity=Activity.BACKGROUND)
    assert caught.value.status == 401 and caught.value.headers["X-Session-State"] == "expired"


def test_session_t02_human_activity_extends_idle_but_never_past_absolute(world) -> None:  # type: ignore[no-untyped-def]
    _, clock, _ = world
    admit(world)
    refused_at = None
    for _ in range(80):  # a human acts every 9 minutes, indefinitely
        clock.advance(minutes=9)
        try:
            admit(world, activity=Activity.HUMAN_COMMAND)
        except ApiError:
            refused_at = clock.now - T0
            break
    assert refused_at is not None
    assert timedelta(hours=7, minutes=50) < refused_at <= timedelta(hours=8, minutes=9)


def test_session_t03_expiry_is_terminal_and_reenrollment_needs_a_new_login(world) -> None:  # type: ignore[no-untyped-def]
    session, clock, _ = world
    admit(world)
    clock.advance(minutes=11)
    with pytest.raises(ApiError):
        admit(world)
    assert session.scalars(select(UserSession.revoked_reason)).one() == "idle_expired"
    clock.advance(minutes=1)
    with pytest.raises(ApiError):  # the same sid cannot be resurrected by a later request
        admit(world, activity=Activity.HUMAN_COMMAND)
    admit(world, sid="sid-2", auth_time=clock.now)  # a new login has a new sid: new lease


def test_session_t04_absolute_lifetime_counts_from_authentication_not_enrollment(world) -> None:  # type: ignore[no-untyped-def]
    _, clock, _ = world
    old_login = clock.now - timedelta(hours=8, minutes=1)
    with pytest.raises(ApiError):  # an 8 h 1 min old admin authentication cannot enroll
        admit(world, auth_time=old_login)
    admit(world, sid="sid-ok", auth_time=clock.now - timedelta(hours=7, minutes=55))
    clock.advance(minutes=6)
    with pytest.raises(ApiError):
        admit(world, sid="sid-ok", activity=Activity.HUMAN_COMMAND)


def test_session_t05_logout_all_revokes_leases_and_blocks_older_authentications(world) -> None:  # type: ignore[no-untyped-def]
    session, clock, enforcer = world
    admit(world, sid="a")
    admit(world, sid="b")
    clock.advance(seconds=30)
    assert (
        enforcer.revoke_subject(session, tenant_id=TENANT, subject=str(USER), reason="logout_all")
        == 2
    )
    session.commit()
    for sid in ("a", "b"):
        with pytest.raises(ApiError):
            admit(world, sid=sid)
    with pytest.raises(ApiError):  # a token authenticated before the horizon cannot enroll
        admit(world, sid="c", auth_time=T0)
    clock.advance(seconds=1)
    admit(world, sid="d", auth_time=clock.now)  # a login after the horizon is fine


def test_session_t06_role_policy_uses_the_strictest_held_role_and_overrides() -> None:
    both = limits_for(frozenset({"sbam-fde", "sbam-admin"}))
    assert min(lim.idle for lim in both) == timedelta(minutes=10)
    (fde,) = limits_for(frozenset({"sbam-fde"}))
    assert (fde.idle, fde.absolute) == (timedelta(minutes=30), timedelta(hours=12))
    (op,) = limits_for(frozenset({"super-admin"}))
    assert (op.idle, op.absolute) == (timedelta(minutes=5), timedelta(hours=4))
    custom = Limits(
        timedelta(minutes=20), timedelta(hours=6), timedelta(minutes=5), timedelta(minutes=5)
    )
    (over,) = limits_for(frozenset({"sbam-fde"}), {SessionRole.FDE: custom})
    assert over.idle == timedelta(minutes=20)
    with pytest.raises(ApiError):
        limits_for(frozenset({"unrelated"}))


def test_session_t07_activity_classification_never_counts_reads_or_background() -> None:
    assert classify("GET") is Activity.BACKGROUND
    assert classify("HEAD") is Activity.BACKGROUND
    assert classify("POST", background=True) is Activity.BACKGROUND
    assert classify("POST") is Activity.HUMAN_COMMAND
    assert classify("POST", explicit_continue=True) is Activity.EXPLICIT_CONTINUE
    assert classify("DELETE") is Activity.HUMAN_COMMAND


def test_session_t08_a_token_without_session_id_cannot_be_enforced(world) -> None:  # type: ignore[no-untyped-def]
    session, _, enforcer = world
    with pytest.raises(ApiError):
        enforcer.admit(
            session,
            tenant_id=TENANT,
            subject=str(USER),
            sid=None,
            client_id=None,
            roles=frozenset({"sbam-fde"}),
            auth_time=None,
            issued_at=None,
            activity=Activity.BACKGROUND,
        )


def test_session_t09_missing_or_future_auth_time_is_refused_not_replaced_by_now(world) -> None:  # type: ignore[no-untyped-def]
    session, clock, enforcer = world
    for auth_time in (None, 0, int((clock.now + timedelta(minutes=5)).timestamp())):
        with pytest.raises(ApiError):
            enforcer.admit(
                session,
                tenant_id=TENANT,
                subject=str(USER),
                sid="x",
                client_id="sbam-admin",
                roles=frozenset({"sbam-admin"}),
                auth_time=auth_time,
                issued_at=None,
                activity=Activity.BACKGROUND,
            )
    assert session.scalars(select(UserSession)).first() is None  # nothing was enrolled


def test_session_t10_the_enrolled_binding_must_match_subject_and_client(world) -> None:  # type: ignore[no-untyped-def]
    session, clock, enforcer = world
    admit(world)
    for subject, client in ((str(uuid.uuid4()), "sbam-admin"), (str(USER), "sbam-fde")):
        with pytest.raises(ApiError):
            enforcer.admit(
                session,
                tenant_id=TENANT,
                subject=subject,
                sid=SID,
                client_id=client,
                roles=frozenset({"sbam-admin"}),
                auth_time=int(clock.now.timestamp()),
                issued_at=None,
                activity=Activity.BACKGROUND,
            )
    with pytest.raises(ApiError):  # and the lease is now burned for the rightful holder too
        admit(world)


def test_session_t11_caps_only_tighten_over_the_life_of_a_lease(world) -> None:  # type: ignore[no-untyped-def]
    session, clock, _ = world
    admit(world, roles=frozenset({"sbam-fde"}))  # enrolled as FDE: 30 min idle
    admit(world, roles=frozenset({"sbam-fde", "sbam-admin"}))  # demoted view: 10 min applies now
    row = session.scalars(select(UserSession)).one()
    assert row.idle_seconds == 600
    session.refresh(row)
    admit(world, roles=frozenset({"sbam-fde"}))  # a later loosening must not lengthen it
    session.refresh(row)
    assert row.idle_seconds == 600
    clock.advance(minutes=11)
    with pytest.raises(ApiError):
        admit(world, roles=frozenset({"sbam-fde"}))
