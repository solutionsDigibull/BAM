# ruff: noqa: E501
"""`bam_auth.mirror_login_v1` (item B, RED-approved): the first-request users-mirror on the routed COMMAND login.

Real PostgreSQL through the gated app. R1 activation needs a VERIFIED mailbox equal to the invited address AND an
eligible invitation state, in one conditional UPDATE; R2 roles only for an ACTIVE row; R4 the request path never
creates a membership row; one LOGIN and one activation audit under parallel first requests; tenant from the
principal; EXECUTE only for the COMMAND group; the owner cannot UPDATE `portal_roles`."""

import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from joined_pg_harness import World, _gated, key, scalar, world
from sbam_api.tenancy.principal_sessions import PrincipalPurpose
from test_auth import TENANT_B
from test_db_routing_on_postgres import TENANT_A


def _seed_invited(
    w: World, email: str, *, invitation: str | None = "PENDING", roles: str = "{sbam-fde}"
) -> uuid.UUID:
    sub = uuid.uuid4()
    with w.root() as root:
        root.execute(
            "INSERT INTO sbam.users(id,tenant_id,keycloak_sub,email,portal_roles,status,row_version) "
            "VALUES(%s,%s,%s,%s,%s,'INVITED',1)",
            (sub, TENANT_A, str(sub), email, roles),
        )
        if invitation is not None:
            expires = datetime.now(UTC) + timedelta(days=1)
            root.execute(
                "INSERT INTO sbam.invitations(id,tenant_id,email,roles,membership,state,token_hash,expires_at,resend_count,row_version) "
                "VALUES(%s,%s,%s,%s,false,%s,%s,%s,0,1)",
                (
                    uuid.uuid4(),
                    TENANT_A,
                    email,
                    "{sbam-fde}",
                    invitation,
                    uuid.uuid4().hex + uuid.uuid4().hex,
                    expires,
                ),
            )
    return sub


def _token(w: World, sub: uuid.UUID, email: str, *, verified: bool, sid: str = "mirror-sid") -> str:
    return w.realm.token(
        sub,
        tenant_id=[str(TENANT_A)],
        sid=sid,
        auth_time=int(datetime.now(UTC).timestamp()),
        azp="sbam-fde",
        email=email,
        email_verified=verified,
        realm_access={"roles": ["sbam-fde"]},
    )


def _status(w: World, sub: uuid.UUID) -> str:
    return str(scalar(w, "SELECT status FROM sbam.users WHERE id=%s", (sub,)))


def _audits(w: World, sub: uuid.UUID, action: str) -> int:
    return int(
        scalar(
            w,
            "SELECT count(*) FROM sbam.audit_log WHERE action=%s AND entity_id=%s",
            (action, str(sub)),
        )
    )


def _first(w: World, token: str) -> Any:
    return _gated(w, "GET", "/projects", token)


CALL = "SELECT status, portal_roles, activated, logged_in, email_changed FROM bam_auth.mirror_login_v1(:s,:e,:d,:sid,:v)"


def _mirror(
    w: World,
    sub: uuid.UUID,
    email: str | None,
    *,
    verified: bool,
    sid: str | None = "sid-1",
    tenant: uuid.UUID = TENANT_A,
) -> Any:
    """The routine as the tenant's COMMAND login calls it (what `SqlUserDirectory.sync` does under routing)."""
    from sqlalchemy import text

    with w.manager.session(tenant, PrincipalPurpose.COMMAND) as session:
        row = session.execute(
            text(CALL), {"s": str(sub), "e": email, "d": None, "sid": sid, "v": verified}
        ).first()
        session.commit()
    return row


# NOTE (finding): under the central authority `admit_session_v1` already refuses a non-ACTIVE user BEFORE
# `sync()` runs (no_current_grant), so an INVITED subject never reaches the mirror over HTTP while admission is on.
# The routine is the defense in depth for every path where the mirror does run; its R1/R2 behaviour is therefore
# proven by calling it as the COMMAND login, and the HTTP tests prove the end-to-end refusals.


@pytest.mark.parametrize("origin", ["PENDING", "ACCEPTED"])
def test_mirror01_unverified_mailbox_never_activates_and_returns_no_roles(
    world: World, origin: str
) -> None:
    email = f"m01-{origin.lower()}-{uuid.uuid4().hex[:6]}@example.test"
    sub = _seed_invited(world, email, invitation=origin)
    row = _mirror(world, sub, email, verified=False)
    assert (
        row is not None
        and row.status == "INVITED"
        and list(row.portal_roles) == []
        and row.activated is False
    )
    assert _status(world, sub) == "INVITED" and _audits(world, sub, "USER_ACTIVATED") == 0
    res = _first(
        world, _token(world, sub, email, verified=False)
    )  # and over HTTP: refused, still INVITED
    assert res.status_code in {401, 403}, res.text
    assert _status(world, sub) == "INVITED"


def test_mirror02_verified_mailbox_with_eligible_state_activates_exactly_once(world: World) -> None:
    for origin in ("PENDING", "ACCEPTED"):
        email = f"m02-{origin.lower()}-{uuid.uuid4().hex[:6]}@example.test"
        sub = _seed_invited(world, email, invitation=origin)
        row = _mirror(world, sub, email, verified=True)
        assert (
            row.status == "ACTIVE"
            and list(row.portal_roles) == ["sbam-fde"]
            and row.activated is True
        )
        assert _status(world, sub) == "ACTIVE" and _audits(world, sub, "USER_ACTIVATED") == 1
        again = _mirror(world, sub, email, verified=True)  # idempotent: nothing more is written
        assert again.activated is False and again.logged_in is False
        assert _audits(world, sub, "USER_ACTIVATED") == 1 and _audits(world, sub, "LOGIN") == 1
    # an EXPIRED / REVOKED invitation, no invitation at all, or another mailbox: stays INVITED with no roles
    for label, invitation, claimed in (
        ("exp", "EXPIRED", None),
        ("rev", "REVOKED", None),
        ("none", None, None),
        ("other", "PENDING", "someone.else@example.test"),
    ):
        email = f"m02{label}-{uuid.uuid4().hex[:6]}@example.test"
        sub = _seed_invited(world, email, invitation=invitation)
        row = _mirror(world, sub, claimed or email, verified=True)
        assert row.status == "INVITED" and list(row.portal_roles) == [], label
        assert _status(world, sub) == "INVITED" and _audits(world, sub, "USER_ACTIVATED") == 0, (
            label
        )
    # a provisioning operation in an ACTIVE checkpoint is also eligible only with the right subject/checkpoint
    # (covered by the existing provisioning suites; the invitation legs above are the R1 states)


def test_mirror03_self_registration_is_refused_and_writes_nothing(world: World) -> None:
    before = scalar(world, "SELECT count(*) FROM sbam.users WHERE tenant_id=%s", (TENANT_A,))
    stranger = uuid.uuid4()
    assert (
        _mirror(world, stranger, "stranger@example.test", verified=True) is None
    )  # the routine never inserts
    res = _first(world, _token(world, stranger, "stranger@example.test", verified=True))
    assert res.status_code == 401, res.text
    assert (
        scalar(world, "SELECT count(*) FROM sbam.users WHERE tenant_id=%s", (TENANT_A,)) == before
    )
    assert (
        scalar(world, "SELECT count(*) FROM sbam.users WHERE keycloak_sub=%s", (str(stranger),))
        == 0
    )


def test_mirror04_parallel_first_requests_log_in_and_activate_once(world: World) -> None:
    email = f"m04-{uuid.uuid4().hex[:6]}@example.test"
    sub = _seed_invited(world, email)
    rows: list[Any] = []

    def one() -> None:
        rows.append(_mirror(world, sub, email, verified=True, sid="m04-sid"))

    threads = [threading.Thread(target=one) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(120)
    assert len(rows) == 6 and all(
        r.status == "ACTIVE" for r in rows
    )  # the row lock queued them: none saw INVITED
    assert sum(1 for r in rows if r.activated) == 1  # one conditional UPDATE changed the row
    assert _audits(world, sub, "USER_ACTIVATED") == 1
    assert _audits(world, sub, "LOGIN") == 1  # one LOGIN per new session
    assert sum(1 for r in rows if r.logged_in) == 1


def test_mirror05_tenant_comes_from_the_principal_and_only_command_may_execute(
    world: World,
) -> None:
    from sqlalchemy import text

    email = f"m05-{uuid.uuid4().hex[:6]}@example.test"
    sub = _seed_invited(world, email)
    # tenant B's COMMAND login with tenant A's subject: no row, nothing written (tenant is never an argument)
    assert _mirror(world, sub, email, verified=True, tenant=TENANT_B) is None
    assert _status(world, sub) == "INVITED" and _audits(world, sub, "USER_ACTIVATED") == 0
    params = {"s": str(sub), "e": email, "d": None, "sid": "x5", "v": True}
    for purpose in (PrincipalPurpose.READ, PrincipalPurpose.JOB, PrincipalPurpose.PRIVATE):
        with world.manager.session(TENANT_A, purpose) as session:
            with pytest.raises(Exception, match="permission denied"):
                session.execute(text(CALL), params)
    assert (
        scalar(
            world,
            "SELECT has_function_privilege('public','bam_auth.mirror_login_v1(text,text,text,text,boolean)','EXECUTE')",
        )
        is False
    )
    for column, expected in (
        ("status", True),
        ("email", True),
        ("last_session_id", True),
        ("portal_roles", False),
        ("tenant_id", False),
        ("keycloak_sub", False),
    ):
        assert (
            scalar(
                world,
                "SELECT has_column_privilege('bam_auth_owner','sbam.users',%s,'UPDATE')",
                (column,),
            )
            is expected
        ), column
    with world.root() as root:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            root.execute("SET ROLE bam_auth_owner")
            root.execute("UPDATE sbam.users SET portal_roles='{sbam-admin}' WHERE id=%s", (sub,))


def test_mirror06_an_active_users_first_request_mirrors_metadata_through_the_routine(
    world: World,
) -> None:
    from joined_pg_harness import seed_fde_project

    fde, _pid = seed_fde_project(world, "Mirror06")
    email = f"m06-{uuid.uuid4().hex[:6]}@example.test"
    token = world.realm.token(
        fde, tenant_id=[str(TENANT_A)], sid="m06-sid", auth_time=int(datetime.now(UTC).timestamp()),
        azp="sbam-fde", email=email, email_verified=True, realm_access={"roles": ["sbam-fde"]},
    )  # fmt: skip
    assert _first(world, token).status_code == 200
    assert scalar(world, "SELECT email FROM sbam.users WHERE id=%s", (fde,)) == email
    assert _audits(world, fde, "LOGIN") == 1 and _audits(world, fde, "USER_EMAIL_CHANGED") == 1
    assert _first(world, token).status_code == 200  # cached/idempotent: nothing more
    assert _audits(world, fde, "LOGIN") == 1
    # an UNVERIFIED mailbox never rewrites the address activation/invitations are matched against
    token2 = world.realm.token(
        fde, tenant_id=[str(TENANT_A)], sid="m06-sid2", auth_time=int(datetime.now(UTC).timestamp()),
        azp="sbam-fde", email="attacker@example.test", email_verified=False, realm_access={"roles": ["sbam-fde"]},
    )  # fmt: skip
    _first(world, token2)
    assert scalar(world, "SELECT email FROM sbam.users WHERE id=%s", (fde,)) == email


def _seed_provisioning(
    w: World, sub: uuid.UUID, checkpoint: str, *, deleted: bool = False, subject: str | None = None
) -> None:
    """One INVITATION provisioning operation bound to `subject` (default: the user's own) at `checkpoint`."""
    state = checkpoint
    idp_subject = (
        None if checkpoint in {"AWAITING_ACCEPTANCE", "PENDING"} else (subject or str(sub))
    )
    with w.root() as root:
        root.execute(
            "INSERT INTO sbam.identity_provisioning_operations(id,tenant_id,source_kind,source_id,request_snapshot,"
            "ownership_marker,idp_subject,state,checkpoint,attempts,lease_fence,deleted_at,row_version) "
            "VALUES(%s,%s,'INVITATION',%s,'{}'::jsonb,%s,%s,%s,%s,0,0,%s,1)",
            (
                uuid.uuid4(),
                TENANT_A,
                uuid.uuid4(),
                uuid.uuid4(),
                idp_subject,
                state,
                checkpoint,
                datetime.now(UTC) if deleted else None,
            ),
        )


def test_mirror07_the_provisioning_leg_is_its_own_activation_authority(world: World) -> None:
    # no invitation record at all: only the provisioning operation can make the subject eligible
    for checkpoint in ("ACTIVE", "COMPLETE"):
        email = f"m07-{checkpoint.lower()}-{uuid.uuid4().hex[:6]}@example.test"
        sub = _seed_invited(world, email, invitation=None)
        _seed_provisioning(world, sub, checkpoint)
        row = _mirror(world, sub, email, verified=True)
        assert row.status == "ACTIVE" and row.activated is True, checkpoint
        assert _audits(world, sub, "USER_ACTIVATED") == 1, checkpoint
        # the same operation without a verified mailbox would not have activated
    email = f"m07-unverified-{uuid.uuid4().hex[:6]}@example.test"
    sub = _seed_invited(world, email, invitation=None)
    _seed_provisioning(world, sub, "COMPLETE")
    row = _mirror(world, sub, email, verified=False)
    assert (
        row.status == "INVITED"
        and list(row.portal_roles) == []
        and _audits(world, sub, "USER_ACTIVATED") == 0
    )
    # PREPARED / PENDING / AWAITING_ACCEPTANCE, a deleted operation, a missing one, or another subject's: no activation
    cases: tuple[tuple[str, str | None, bool, str | None], ...] = (("prepared", "PREPARED", False, None), ("pending", "PENDING", False, None), ("awaiting", "AWAITING_ACCEPTANCE", False, None),
             ("deleted", "COMPLETE", True, None), ("othersub", "COMPLETE", False, "someone-else-subject"), ("missing", None, False, None))  # fmt: skip
    for label, maybe_checkpoint, deleted, idp_subject_override in cases:
        email = f"m07{label}-{uuid.uuid4().hex[:6]}@example.test"
        sub = _seed_invited(world, email, invitation=None)
        if maybe_checkpoint is not None:
            _seed_provisioning(
                world, sub, maybe_checkpoint, deleted=deleted, subject=idp_subject_override
            )
        row = _mirror(world, sub, email, verified=True)
        assert row.status == "INVITED" and list(row.portal_roles) == [], label
        assert _status(world, sub) == "INVITED" and _audits(world, sub, "USER_ACTIVATED") == 0, (
            label
        )


def _inv_state(w: World, email: str) -> str:
    return str(
        scalar(
            w,
            "SELECT state FROM sbam.invitations WHERE tenant_id=%s AND lower(email)=lower(%s)",
            (TENANT_A, email),
        )
    )


def test_mirror08_activation_spends_the_pending_invitation_once_and_is_not_redeemable_again(
    world: World,
) -> None:
    email = f"m08-{uuid.uuid4().hex[:6]}@example.test"
    sub = _seed_invited(world, email)
    assert _inv_state(world, email) == "PENDING"
    assert _mirror(world, sub, email, verified=True).activated is True
    assert _inv_state(world, email) == "ACCEPTED"  # single use: spent in the same transaction
    # the owner may update the invitation's lifecycle columns only
    for column, expected in (
        ("state", True),
        ("accepted_at", True),
        ("email", False),
        ("token_hash", False),
        ("roles", False),
        ("expires_at", False),
    ):
        assert (
            scalar(
                world,
                "SELECT has_column_privilege('bam_auth_owner','sbam.invitations',%s,'UPDATE')",
                (column,),
            )
            is expected
        ), column
    # a direct-invite marker token is not 64 hex: no presented token hash can ever redeem it
    from sbam_api.identity.service import DIRECT_TOKEN_PREFIX

    assert not __import__("re").fullmatch(r"[0-9a-f]{64}", DIRECT_TOKEN_PREFIX + uuid.uuid4().hex)
