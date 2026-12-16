# ruff: noqa: E501
"""An EXISTING account joins another tenant: invitation, acceptance, and the account-wide rules.

SQLite + the real app (same world as the invitation API tests). The two-connection race on the
single-use UPDATE is a PostgreSQL property: tests/unit/test_membership_invitations_postgres.py."""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from invitations_harness import InvitationWorld
from sbam_api.core.workspace import Workspace
from sbam_api.email.models import EmailOutbox
from sbam_api.identity.idp_sync import converge_user
from sbam_api.identity.models import User
from sbam_api.invitations.models import Invitation
from sbam_contracts.invitations import InvitationState
from sqlalchemy import select, update
from test_auth import TENANT_A, TENANT_B

SUB = uuid.UUID("5d0e6c0a-0000-4000-8000-00000000a001")  # an account that lives in tenant B
EMAIL = "traveller@example.com"


@pytest.fixture
def w(tmp_path: Path) -> Iterator[InvitationWorld]:
    world = InvitationWorld(tmp_path)
    with world.sessions() as s:  # the account's FIRST membership: an admin of tenant B
        s.add(
            User(
                id=SUB,
                tenant_id=TENANT_B,
                keycloak_sub=str(SUB),
                email=EMAIL,
                portal_roles=["sbam-admin"],
                status="ACTIVE",
                row_version=1,
            )
        )
        s.commit()
    yield world
    world.client.close()


def account(
    w: InvitationWorld, *, sub: uuid.UUID = SUB, email: str | None = EMAIL, verified: bool = True
) -> str:
    """A signed-in account with NO tenant claim (the workspace is chosen later), both portal roles."""
    claims: dict[str, Any] = {
        "realm_access": {"roles": ["sbam-fde", "sbam-admin"]},
        "tenant_id": None,
        "sid": "sess-1",
        "email": email,
        "email_verified": verified,
    }
    return w.realm.token(sub, **claims)


def invite(w: InvitationWorld, email: str = EMAIL, roles: Any = None) -> tuple[uuid.UUID, str]:
    res = w.call(
        "POST",
        "/admin/memberships/invitations",
        w.admin_a(),
        json={"email": email, "roles": roles or ["sbam-fde"]},
    )
    assert res.status_code == 201, res.text
    with w.sessions() as s:
        mail = s.scalars(select(EmailOutbox).order_by(EmailOutbox.created_at.desc())).first()
        assert mail is not None and mail.context is not None
        url = mail.context["accept_url"]
    assert "/accept-membership" in url  # its own page, not the account-creation one
    return uuid.UUID(res.json()["id"]), parse_qs(urlsplit(url).query)["token"][0]


def accept(w: InvitationWorld, token: str, bearer: str | None = None) -> Any:
    return w.call("POST", "/memberships/accept", bearer or account(w), json={"token": token})


def member_rows(w: InvitationWorld, tenant: uuid.UUID, sub: uuid.UUID = SUB) -> list[User]:
    with w.sessions() as s:
        rows = list(
            s.scalars(select(User).where(User.tenant_id == tenant, User.keycloak_sub == str(sub)))
        )
        s.expunge_all()
        return rows


def state(w: InvitationWorld, invitation_id: uuid.UUID) -> str:
    return w.row(invitation_id).state


def test_mem01_an_existing_account_joins_with_exactly_the_invited_role_and_its_own_row(
    w: InvitationWorld,
) -> None:
    invitation_id, token = invite(w)
    res = accept(w, token)
    assert res.status_code == 200, res.text
    assert res.json() == {"tenant_id": str(TENANT_A), "name": "Tenant A", "roles": ["sbam-fde"]}
    [row] = member_rows(w, TENANT_A)
    assert row.status == "ACTIVE" and row.portal_roles == ["sbam-fde"]
    assert row.id == uuid.uuid5(TENANT_A, str(SUB)) != SUB  # its own tenant-local identity
    assert row.idp_sync_pending_at is not None and row.idp_synced_roles == []  # Keycloak is told
    assert state(w, invitation_id) == InvitationState.ACCEPTED.value
    assert "MEMBERSHIP_ACCEPTED" in w.audit_actions()
    # the account's other tenant is exactly as it was: nothing transferred, nothing removed
    [home] = member_rows(w, TENANT_B)
    assert home.portal_roles == ["sbam-admin"] and home.id == SUB


def test_mem02_the_token_is_single_use(w: InvitationWorld) -> None:
    _, token = invite(w)
    assert accept(w, token).status_code == 200
    again = accept(w, token)
    assert again.status_code == 404
    assert len(member_rows(w, TENANT_A)) == 1


def test_mem03_another_account_gets_the_same_404_and_does_not_burn_the_token(
    w: InvitationWorld,
) -> None:
    invitation_id, token = invite(w)
    stranger = account(w, sub=uuid.uuid4(), email="someone.else@example.com")
    assert accept(w, token, stranger).status_code == 404
    assert state(w, invitation_id) == "PENDING"  # still there for the invited account
    assert member_rows(w, TENANT_A) == []
    assert accept(w, token).status_code == 200


def test_mem04_an_unverified_or_missing_email_cannot_accept_and_burns_nothing(
    w: InvitationWorld,
) -> None:
    invitation_id, token = invite(w)
    assert accept(w, token, account(w, verified=False)).status_code == 404
    assert accept(w, token, account(w, email=None)).status_code == 404
    assert state(w, invitation_id) == "PENDING"


def test_mem05_expired_and_revoked_invitations_cannot_be_accepted(w: InvitationWorld) -> None:
    expired_id, expired = invite(w)
    with w.sessions() as s:
        s.execute(
            update(Invitation)
            .where(Invitation.id == expired_id)
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        s.commit()
    assert accept(w, expired).status_code == 404
    revoked_id, revoked = invite(w, email="second@example.com")
    got = w.call("GET", f"/admin/invitations/{revoked_id}", w.admin_a())
    assert (
        w.call(
            "POST",
            f"/admin/invitations/{revoked_id}/revoke",
            w.admin_a(),
            headers={"if-match": got.headers["etag"]},
        ).status_code
        == 200
    )
    assert accept(w, revoked, account(w, email="second@example.com")).status_code == 404
    assert member_rows(w, TENANT_A) == []


def test_mem06_the_two_kinds_of_invitation_never_accept_each_others_tokens(
    w: InvitationWorld,
) -> None:
    invitation_id, membership_token = invite(w)
    assert w.accept(membership_token).status_code == 404  # the anonymous account-creation accept
    assert state(w, invitation_id) == "PENDING"
    ordinary = w.invite(email="new.hire@example.com")  # an account-creation invitation
    assert accept(w, ordinary.token, account(w, email="new.hire@example.com")).status_code == 404
    assert w.row(ordinary.id).state == "PENDING"


def test_mem07_a_membership_is_never_revived_and_burns_nothing_when_it_cannot_be_created(
    w: InvitationWorld,
) -> None:
    invitation_id, token = invite(w)
    with w.sessions() as s:  # the account was already a member of tenant A and was removed
        s.add(
            User(
                id=uuid.uuid4(),
                tenant_id=TENANT_A,
                keycloak_sub=str(SUB),
                email=EMAIL,
                portal_roles=["sbam-fde"],
                status="DEACTIVATED",
                row_version=1,
            )
        )
        s.commit()
    assert accept(w, token).status_code == 404
    assert state(w, invitation_id) == "PENDING"
    [row] = member_rows(w, TENANT_A)
    assert row.status == "DEACTIVATED"  # an admin reactivates a member; an invitation never does


def test_mem08_a_suspended_tenant_cannot_gain_members(w: InvitationWorld) -> None:
    invitation_id, token = invite(w)
    with w.sessions() as s:
        from sbam_api.identity.models import Tenant

        tenant = s.get(Tenant, TENANT_A)
        assert tenant is not None
        tenant.status = "SUSPENDED"
        s.commit()
    assert accept(w, token).status_code == 404
    assert state(w, invitation_id) == "PENDING" and member_rows(w, TENANT_A) == []


def test_mem09_only_portal_roles_in_the_invitation_become_grants(w: InvitationWorld) -> None:
    _, token = invite(w, roles=["sbam-admin"])
    res = accept(w, token)
    assert res.status_code == 200 and res.json()["roles"] == [
        "sbam-admin"
    ]  # what was invited, no more


def test_mem10_the_platform_operator_account_cannot_use_the_customer_membership_route(
    w: InvitationWorld,
) -> None:
    _, token = invite(w)
    operator = w.realm.token(
        uuid.uuid4(),
        realm_access={"roles": ["super-admin"]},
        tenant_id=None,
        email=EMAIL,
        email_verified=True,
        sid="s",
    )
    assert accept(w, token, operator).status_code == 403
    assert w.call("POST", "/memberships/accept", None, json={"token": token}).status_code == 401


def test_mem11_creating_a_membership_invitation_never_reveals_whether_the_account_exists(
    w: InvitationWorld,
) -> None:
    existing = w.call(
        "POST",
        "/admin/memberships/invitations",
        w.admin_a(),
        json={"email": EMAIL, "roles": ["sbam-fde"]},
    )
    unknown = w.call(
        "POST",
        "/admin/memberships/invitations",
        w.admin_a(),
        json={"email": "nobody.here@example.com", "roles": ["sbam-fde"]},
    )
    assert existing.status_code == unknown.status_code == 201
    assert sorted(existing.json()) == sorted(unknown.json())  # the same shape for both


# --- Keycloak follows the ACCOUNT, not one tenant's row ----------------------------------------------


class Keycloak:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.owned: dict[tuple[uuid.UUID, str, str], str] = {}

    def set_enabled(self, user_id: str, enabled: bool) -> None:
        self.calls.append(("enabled", enabled))

    def invite(self, tenant_id: uuid.UUID, org_id: str | None, email: str, roles: list[str]) -> str:
        self.calls.append(("invite", (tenant_id, org_id, email, roles)))
        return "invited-user"

    def invite_owned(
        self, tenant_id: uuid.UUID, org_id: str | None, email: str, roles: list[str], operation: str
    ) -> str:
        user_id = self.invite(tenant_id, org_id, email, roles)
        self.owned[(tenant_id, email, operation)] = user_id
        return user_id

    def find_owned(self, tenant_id: uuid.UUID, email: str, operation: str) -> str | None:
        return self.owned.get((tenant_id, email, operation))

    def set_roles(self, user_id: str, before: list[str], after: list[str]) -> None:
        self.calls.append(("roles", (before, after)))

    def logout(self, user_id: str) -> None:
        self.calls.append(("logout", None))

    def delete(self, user_id: str) -> None:
        self.calls.append(("delete", user_id))


def other(tenant: uuid.UUID, roles: list[str]) -> Workspace:
    return Workspace(tenant, "Other", uuid.uuid4(), frozenset(roles), "ACTIVE")


def pending_row(w: InvitationWorld, *, status: str, roles: list[str], held: list[str]) -> uuid.UUID:
    row_id = uuid.uuid4()
    with w.sessions() as s:
        s.add(
            User(
                id=row_id,
                tenant_id=TENANT_A,
                keycloak_sub=str(SUB),
                email=EMAIL,
                portal_roles=roles,
                status=status,
                idp_sync_pending_at=datetime.now(UTC),
                idp_synced_roles=held,
                row_version=1,
            )
        )
        s.commit()
    return row_id


def test_mem12_deactivating_in_one_tenant_keeps_the_account_enabled_while_another_membership_is_active(
    w: InvitationWorld,
) -> None:
    row_id = pending_row(w, status="DEACTIVATED", roles=["sbam-fde"], held=["sbam-fde"])
    kc = Keycloak()
    assert (
        converge_user(
            w.sessions, kc, row_id, memberships=lambda sub: [other(TENANT_B, ["sbam-admin"])]
        )
        is True
    )
    assert ("enabled", True) in kc.calls and ("enabled", False) not in kc.calls


def test_mem13_the_last_membership_deactivated_disables_the_account(w: InvitationWorld) -> None:
    row_id = pending_row(w, status="DEACTIVATED", roles=["sbam-fde"], held=["sbam-fde"])
    kc = Keycloak()
    assert converge_user(w.sessions, kc, row_id, memberships=lambda sub: []) is True
    assert ("enabled", False) in kc.calls


def test_mem14_a_role_removed_in_one_tenant_is_kept_while_another_tenant_still_grants_it(
    w: InvitationWorld,
) -> None:
    row_id = pending_row(w, status="ACTIVE", roles=["sbam-fde"], held=["sbam-admin", "sbam-fde"])
    kc = Keycloak()
    assert (
        converge_user(
            w.sessions, kc, row_id, memberships=lambda sub: [other(TENANT_B, ["sbam-admin"])]
        )
        is True
    )
    assert not [c for c in kc.calls if c[0] == "roles"]  # union unchanged: nothing to remove


def test_mem15_unreadable_memberships_mean_not_converged_never_disable(w: InvitationWorld) -> None:
    row_id = pending_row(w, status="DEACTIVATED", roles=["sbam-fde"], held=["sbam-fde"])
    kc = Keycloak()

    def broken(sub: str) -> list[Workspace]:
        raise RuntimeError("directory unavailable")

    assert converge_user(w.sessions, kc, row_id, memberships=broken) is False
    assert kc.calls == []  # nothing was told to Keycloak; the relay retries
    with w.sessions() as s:
        row = s.get(User, row_id)
        assert row is not None and row.idp_sync_pending_at is not None  # the mark survives
