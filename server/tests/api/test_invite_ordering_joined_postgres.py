# ruff: noqa: F811, F401, E501
"""`/admin/users/invite` on the joined command: AUTHORIZE + RECORD INTENT -> PROVIDER EFFECT -> RECORD RESULT.

The assurance refusal (acr 1 admin, RFC 9470 step-up 401) happens BEFORE any Keycloak call; the intent is audited with a
server operation id; the provider account is created for exactly that operation; the commit carries the same id; an open
intent is reconciled only against an account PROVEN to belong to it (exact email, exactly one, this operation's and this
tenant's markers) and the sweep never re-drives the effect."""

import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from joined_pg_harness import World, _gated, scalar, world
from sbam_api.core.conventions import ApiError
from sbam_api.identity import idp_sync
from sbam_api.identity.keycloak_admin import invite_mail_failed, user_exists
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_db_routing_on_postgres import ADMIN_A, TENANT_A
from test_joined_route_postgres import _FakeUsers, _runtime, _token


class OwnedUsers(_FakeUsers):
    """A provider that records the operation id of every account it creates and can fail on demand."""

    def __init__(self) -> None:
        super().__init__()
        self.owned: dict[str, str] = {}  # kc id -> operation id
        self.fail: ApiError | None = None
        self.unavailable_lookup = False

    def invite_owned(
        self, tenant_id: Any, org_id: Any, email: str, roles: list[str], operation: str
    ) -> str:
        if self.fail is not None:
            raise self.fail
        kc = str(uuid.uuid4())
        self.invited.append(kc)
        self.owned[kc] = operation
        self.emails = getattr(self, "emails", {})
        self.emails[kc] = email
        return kc

    def find_owned(self, tenant_id: Any, email: str, operation: str) -> str | None:
        if self.unavailable_lookup:
            from sbam_api.core.auth import idp_unavailable

            raise idp_unavailable()
        same = [k for k in self.owned if self.emails[k] == email and k not in self.deleted]
        if (
            len(same) > 1
        ):  # the real provider raises for an ambiguous address: the intent stays open
            from sbam_api.core.auth import idp_unavailable

            raise idp_unavailable()
        return same[0] if same and self.owned[same[0]] == operation else None


def _admin_token(world: World, sid: str, acr: str) -> str:
    return world.realm.token(
        ADMIN_A, tenant_id=[str(TENANT_A)], sid=sid, auth_time=int(datetime.now(UTC).timestamp()), azp="sbam-admin",
        acr=acr, email="a@example.test", email_verified=True, realm_access={"roles": ["sbam-admin"]},
    )  # fmt: skip


def _invite(world: World, token: str, email: str, k: str):  # type: ignore[no-untyped-def]
    return _gated(
        world,
        "POST",
        "/admin/users/invite",
        token,
        json={"email": email, "roles": ["sbam-fde"]},
        headers={"Idempotency-Key": k},
    )


def _setup(world: World):  # type: ignore[no-untyped-def]
    time.sleep(1.2)
    app = world.gated_app
    fake = OwnedUsers()
    original = app.state.auth.users
    app.state.auth.users = fake
    app.state.joined_commands = _runtime(world)
    return app, fake, original


def _teardown(app: Any, original: Any) -> None:
    app.state.joined_commands = None
    app.state.auth.users = original


def _count(world: World, action: str, email: str) -> int:
    return int(
        scalar(
            world,
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND after->>'email'=%s",
            (action, email),
        )
    )


def test_iv01_the_provider_effect_runs_only_after_the_intent_is_authorized_and_audited(
    world: World,
) -> None:
    app, fake, original = _setup(world)
    try:
        email = f"iv01-{uuid.uuid4().hex[:8]}@example.test"
        res = _invite(world, _token(world, "iv01"), email, "key-iv01-0001")
        assert res.status_code == 201, res.text
        op = str(
            scalar(
                world,
                "SELECT after->>'operation_id' FROM sbam.audit_log WHERE action='USER_INVITE_REQUESTED' AND after->>'email'=%s",
                (email,),
            )
        )
        assert list(fake.owned.values()) == [op]  # the account was made FOR this operation
        assert (
            scalar(
                world,
                "SELECT after->>'operation_id' FROM sbam.audit_log WHERE action='USER_INVITED' AND after->>'email'=%s",
                (email,),
            )
            == op
        )
        assert scalar(world, "SELECT count(*) FROM sbam.users WHERE email=%s", (email,)) == 1
    finally:
        _teardown(app, original)


def test_iv02_an_acr_1_admin_is_refused_with_the_step_up_401_and_nothing_reaches_the_provider(
    world: World,
) -> None:
    app, fake, original = _setup(world)
    try:
        email = f"iv02-{uuid.uuid4().hex[:8]}@example.test"
        before = len(fake.invited)
        res = _invite(world, _admin_token(world, "iv02", "1"), email, "key-iv02-0001")
        assert res.status_code == 401, res.text
        assert "insufficient_user_authentication" in res.headers.get(
            "www-authenticate", ""
        )  # RFC 9470 step-up, not 403
        assert (
            len(fake.invited) == before and fake.deleted == []
        )  # no provider account was ever created
        assert _count(world, "USER_INVITE_REQUESTED", email) == 0  # and no intent either
    finally:
        _teardown(app, original)


def test_iv03_a_same_key_retry_is_refused_before_any_provider_call(world: World) -> None:
    app, fake, original = _setup(world)
    try:
        email = f"iv03-{uuid.uuid4().hex[:8]}@example.test"
        token = _token(world, "iv03")
        assert _invite(world, token, email, "key-iv03-0001").status_code == 201
        calls = len(fake.invited)
        again = _invite(world, token, f"other-{email}", "key-iv03-0001")
        assert again.status_code in (401, 409) and len(fake.invited) == calls
    finally:
        _teardown(app, original)


def test_iv04_definite_failures_close_the_intent(world: World) -> None:
    app, fake, original = _setup(world)
    try:
        token = _token(world, "iv04")
        skipped = f"iv04s-{uuid.uuid4().hex[:8]}@example.test"
        fake.fail = user_exists()
        assert (
            _invite(world, token, skipped, "key-iv04-0001").status_code == 201
        )  # indistinguishable from a real invite
        assert _count(world, "USER_INVITE_SKIPPED", skipped) == 1
        failed = f"iv04f-{uuid.uuid4().hex[:8]}@example.test"
        fake.fail = invite_mail_failed()
        assert _invite(world, token, failed, "key-iv04-0002").status_code == 503
        assert _count(world, "USER_INVITE_FAILED", failed) == 1
    finally:
        _teardown(app, original)


def _owner_session(world: World) -> Session:
    url = make_url(world.dsn).set(drivername="postgresql+psycopg", database=world.database)
    return Session(create_engine(url.render_as_string(hide_password=False)))


def _reconcile(world: World, fake: OwnedUsers) -> tuple[int, int]:
    done = left = 0
    with _owner_session(world) as session:
        d, lft = idp_sync.reconcile_invite_intents(
            session,
            None,
            fake,
            datetime.now(UTC) + timedelta(minutes=1),
            close=idp_sync._close_intent,
        )
        done, left = done + d, left + lft
    return done, left


def test_iv05_an_ambiguous_failure_is_reconciled_only_against_a_proven_account(
    world: World,
) -> None:
    app, fake, original = _setup(world)
    try:
        token = _token(world, "iv05")
        # (a) the provider created the account but the caller never got the id (ambiguous): the sweep deletes THAT account
        email = f"iv05a-{uuid.uuid4().hex[:8]}@example.test"
        real = fake.invite_owned

        def lost(tenant_id: Any, org_id: Any, e: str, roles: list[str], operation: str) -> str:
            real(tenant_id, org_id, e, roles, operation)
            raise ApiError(
                503,
                __import__("sbam_contracts.api", fromlist=["ErrorCode"]).ErrorCode.IDP_UNAVAILABLE,
                "lost response",
            )

        fake.invite_owned = lost  # type: ignore[method-assign]
        assert _invite(world, token, email, "key-iv05-0001").status_code == 503
        fake.invite_owned = real  # type: ignore[method-assign]
        stray = next(k for k, e in fake.emails.items() if e == email)
        # (b) another operation's account for the same email is NOT this intent's: never touched
        other = str(uuid.uuid4())
        fake.owned["decoy"], fake.emails["decoy"] = (
            other,
            email,
        )  # two accounts for the email => ambiguous => no proof
        assert (
            _reconcile(world, fake)[1] >= 1
            and fake.deleted == []
            and _count(world, "USER_INVITE_RECONCILED", email) == 0
        )  # ambiguous: left open, nothing deleted
        del fake.owned["decoy"], fake.emails["decoy"]
        done, _left = _reconcile(world, fake)
        assert done >= 1 and fake.deleted == [
            stray
        ]  # proven (exact email, one account, this operation): deleted
        assert _count(world, "USER_INVITE_RECONCILED", email) == 1
        assert _reconcile(world, fake) == (0, 0)  # closed: never touched again
        # (c) no provider account at all: the intent is closed as FAILED, nothing deleted
        gone = f"iv05c-{uuid.uuid4().hex[:8]}@example.test"
        fake.fail = ApiError(
            503,
            __import__("sbam_contracts.api", fromlist=["ErrorCode"]).ErrorCode.IDP_UNAVAILABLE,
            "down",
        )
        assert _invite(world, token, gone, "key-iv05-0002").status_code == 503
        fake.fail = None
        before = list(fake.deleted)
        _reconcile(world, fake)
        assert _count(world, "USER_INVITE_FAILED", gone) == 1 and fake.deleted == before
        # (d) an unreachable provider leaves the intent open
        fake.fail = ApiError(
            503,
            __import__("sbam_contracts.api", fromlist=["ErrorCode"]).ErrorCode.IDP_UNAVAILABLE,
            "down",
        )
        late = f"iv05d-{uuid.uuid4().hex[:8]}@example.test"
        assert _invite(world, token, late, "key-iv05-0003").status_code == 503
        fake.fail, fake.unavailable_lookup = None, True
        assert _reconcile(world, fake)[1] >= 1 and _count(world, "USER_INVITE_FAILED", late) == 0
    finally:
        _teardown(app, original)
