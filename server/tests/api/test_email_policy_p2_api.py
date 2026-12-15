"""Email-domain policy P2, direct path (SQLite, real app): resend, first admin, email change."""

from datetime import timedelta
from typing import Any

import pytest
from invitations_harness import InvitationWorld
from sbam_api.core.conventions import ApiError
from sbam_api.db.base import utcnow
from sbam_api.email_policy.models import PlatformEmailPolicy
from sbam_api.identity import tenant_admin
from sbam_api.invitations.config import InvitationConfig
from sqlalchemy import update
from test_auth import FDE_A1, TENANT_A, problem
from test_email_policy_api import put, w  # noqa: F401  (the fixture)


def etag_of(res: Any) -> dict[str, str]:
    return {"if-match": res.headers["etag"]}


def test_p2_a01_resend_does_not_mail_an_address_the_policy_no_longer_admits(
    w: InvitationWorld,  # noqa: F811
) -> None:
    inv = w.invite("late@acme.example")
    with w.sessions() as s:
        s.execute(update(type(w.row(inv.id))).values(last_sent_at=utcnow() - timedelta(hours=2)))
        s.commit()
    assert put(w, "allowlist", [("other.example", "company")]).status_code == 200
    before = w.token_of(str(inv.id))
    res = w.call("GET", f"/admin/invitations/{inv.id}", w.admin_a())
    again = w.call("POST", f"/admin/invitations/{inv.id}/resend", w.admin_a(), headers=etag_of(res))
    problem(again, 422, "EMAIL_DOMAIN_NOT_ALLOWED")
    assert w.token_of(str(inv.id)) == before  # no new email was queued
    assert w.row(inv.id).resend_count == 0 and w.row(inv.id).state == "PENDING"
    # the admin re-allows the domain: the same invitation can be resent
    assert put(w, "allowlist", [("acme.example", "company")], version='"1"').status_code == 200
    res = w.call("GET", f"/admin/invitations/{inv.id}", w.admin_a())
    ok = w.call("POST", f"/admin/invitations/{inv.id}/resend", w.admin_a(), headers=etag_of(res))
    assert ok.status_code == 200 and ok.json()["resend_count"] == 1


def test_p2_a02_the_first_admin_invite_obeys_the_platform_denylist_and_a_fresh_tenant_is_open(
    w: InvitationWorld,  # noqa: F811
) -> None:
    config = InvitationConfig()
    with w.sessions() as s:
        s.add(PlatformEmailPolicy(domain="blocked.example", reason="abuse"))
        s.commit()
    with w.sessions() as s:
        with pytest.raises(ApiError) as exc:
            tenant_admin.invite_first_admin(
                s, tenant_id=TENANT_A, email="boss@blocked.example", operator="ops@x", config=config
            )
        assert exc.value.status == 422 and exc.value.code == "EMAIL_DOMAIN_NOT_ALLOWED"
    with w.sessions() as s:  # no tenant row = mode any: any other address is fine
        first = tenant_admin.invite_first_admin(
            s, tenant_id=TENANT_A, email="boss@fresh.example", operator="ops@x", config=config
        )
        assert first is not None


def test_p2_a03_a_verified_email_change_is_mirrored_and_surfaced_never_a_silent_lockout(
    w: InvitationWorld,  # noqa: F811
) -> None:
    assert put(w, "allowlist", [("sbam.test", "company")]).status_code == 200
    ok = w.call("GET", "/me", w.realm.token(FDE_A1, email="old@sbam.test", email_verified=True))
    assert ok.status_code == 200
    moved = w.call(
        "GET", "/me", w.realm.token(FDE_A1, email="new@elsewhere.test", email_verified=True)
    )
    assert moved.status_code == 200  # identity truth: the login is NOT refused
    from sbam_api.identity.models import User
    from sqlalchemy import select

    with w.sessions() as s:
        user = s.scalars(select(User).where(User.keycloak_sub == str(FDE_A1))).one()
        assert user.email == "new@elsewhere.test" and user.status == "ACTIVE"
    items = w.call("GET", "/admin/org/email-policy/impact", w.admin_a()).json()["items"]
    assert [(i["kind"], i["email"]) for i in items if i["email"] == "new@elsewhere.test"] == [
        ("member", "new@elsewhere.test")
    ]
