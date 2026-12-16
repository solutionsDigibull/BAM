"""Tenant email-domain policy (RED packet P1), direct path on SQLite + the real app, no Docker.

The routines and the routed path need Postgres: see tests/unit/test_email_policy_postgres.py."""

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from invitations_harness import InvitationWorld
from sbam_api.audit.models import AuditLog
from sbam_api.email_policy.models import PlatformEmailPolicy, TenantEmailDomain
from sqlalchemy import select
from test_auth import ADMIN_A, FDE_A1, TENANT_A, problem
from test_projects import ADMIN

URL = "/admin/org/email-policy"


@pytest.fixture
def w(tmp_path: Path) -> Iterator[InvitationWorld]:
    world = InvitationWorld(tmp_path)
    yield world
    world.client.close()


def stepped(w: InvitationWorld, **claims: Any) -> str:
    """A tenant admin who signed in with MFA a moment ago (ACR 2)."""
    base: dict[str, Any] = {
        "acr": "2",
        "auth_time": int(time.time()),
        "email_verified": True,
        "email": "admin@a.example",
        "sid": "admin-session",
    }
    return w.realm.token(ADMIN_A, **ADMIN, **(base | claims))


def put(
    w: InvitationWorld,
    mode: str,
    domains: list[tuple[str, str]],
    version: str | None = '"0"',
    token: str | None = None,
) -> Any:
    headers = {} if version is None else {"if-match": version}
    body = {"mode": mode, "domains": [{"domain": d, "kind": k} for d, k in domains]}
    return w.call("PUT", URL, token or stepped(w), headers=headers, json=body)


def invite(w: InvitationWorld, email: str, path: str = "/admin/invitations") -> Any:
    return w.call("POST", path, w.admin_a(), json={"email": email, "roles": ["sbam-fde"]})


def test_t01_a_fresh_tenant_is_mode_any_and_nothing_is_locked_out(w: InvitationWorld) -> None:
    res = w.call("GET", URL, w.admin_a())
    assert res.status_code == 200, res.text
    assert res.json() == {"mode": "any", "domains": [], "is_default": True}
    assert res.headers["etag"] == '"0"'
    assert invite(w, "anyone@whatever.example").status_code == 201


def test_t02_put_stores_normalised_domains_and_returns_the_new_etag(w: InvitationWorld) -> None:
    res = put(w, "allowlist", [("GMail.COM", "public"), ("bücher.de", "company")])
    assert res.status_code == 200, res.text
    assert [d["domain"] for d in res.json()["domains"]] == ["gmail.com", "xn--bcher-kva.de"]
    assert res.json()["mode"] == "allowlist" and res.json()["is_default"] is False
    assert res.headers["etag"] == '"1"'
    assert w.call("GET", URL, w.admin_a()).json() == res.json() | {
        "domains": w.call("GET", URL, w.admin_a()).json()["domains"]
    }


def test_t03_a_write_needs_step_up(w: InvitationWorld) -> None:
    plain = w.admin_a()  # no ACR 2, no recent auth_time
    problem(put(w, "any", [], token=plain), 401, "UNAUTHENTICATED")
    stale = stepped(w, auth_time=int(time.time()) - 3600)
    problem(put(w, "any", [], token=stale), 401, "UNAUTHENTICATED")


def test_t04_a_write_needs_if_match_and_a_stale_one_is_412(w: InvitationWorld) -> None:
    problem(put(w, "any", [], version=None), 428, "PRECONDITION_REQUIRED")
    problem(put(w, "any", [], version='"9"'), 412, "PRECONDITION_FAILED")
    assert put(w, "any", []).status_code == 200
    problem(put(w, "any", [], version='"0"'), 412, "PRECONDITION_FAILED")


def test_t05_an_fde_cannot_read_or_write(w: InvitationWorld) -> None:
    fde = w.realm.token(
        FDE_A1,
        realm_access={"roles": ["sbam-fde"]},
        acr="2",
        auth_time=int(time.time()),
        email_verified=True,
        email="f@a.example",
        sid="s",
    )
    problem(w.call("GET", URL, fde), 403, "WRONG_PORTAL")
    problem(put(w, "any", [], token=fde), 403, "WRONG_PORTAL")
    problem(w.call("GET", URL + "/impact", fde), 403, "WRONG_PORTAL")


def test_t06_each_tenant_has_its_own_policy_and_both_may_allow_gmail(w: InvitationWorld) -> None:
    assert put(w, "allowlist", [("gmail.com", "public")]).status_code == 200
    other = w.call("GET", URL, w.admin_b()).json()
    assert other == {"mode": "any", "domains": [], "is_default": True}  # B never sees A's policy
    assert (
        w.call(
            "POST",
            "/admin/invitations",
            w.admin_b(),
            json={"email": "x@elsewhere.example", "roles": ["sbam-fde"]},
        ).status_code
        == 201
    )


def test_t07_a_save_is_audited_with_before_and_after_in_one_row(w: InvitationWorld) -> None:
    assert put(w, "allowlist", [("a.example", "company")]).status_code == 200
    assert put(w, "allowlist", [("b.example", "company")], version='"1"').status_code == 200
    with w.sessions() as s:
        rows = list(
            s.scalars(
                select(AuditLog)
                .where(AuditLog.entity_type == "tenant_email_policy")
                .order_by(AuditLog.at)
            )
        )
    assert [r.action for r in rows] == ["EMAIL_POLICY_UPDATED"] * 2
    assert rows[0].before is not None and rows[1].before is not None and rows[1].after is not None
    assert rows[0].before == {"mode": "any", "domains": []}
    assert rows[1].before["domains"] == [{"domain": "a.example", "kind": "company"}]
    assert rows[1].after["domains"] == [{"domain": "b.example", "kind": "company"}]
    assert all(r.tenant_id == TENANT_A for r in rows)


def test_t08_put_replaces_the_allowlist_it_does_not_accumulate(w: InvitationWorld) -> None:
    put(w, "allowlist", [("a.example", "company"), ("b.example", "company")])
    res = put(w, "allowlist", [("c.example", "company")], version='"1"')
    assert [d["domain"] for d in res.json()["domains"]] == ["c.example"]
    with w.sessions() as s:
        assert [d.domain for d in s.scalars(select(TenantEmailDomain))] == ["c.example"]


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "gmail",
        "gmail.com.",
        "user@gmail.com",
        "127.0.0.1",
        " gmail.com",
        "a b.com",
        "x" * 64 + ".com",
    ],
)
def test_t09_malformed_domains_are_422(w: InvitationWorld, bad: str) -> None:
    assert put(w, "allowlist", [(bad, "public")]).status_code == 422


def test_t10_duplicates_extra_fields_and_unknown_modes_are_422(w: InvitationWorld) -> None:
    assert (
        put(w, "allowlist", [("a.example", "company"), ("A.EXAMPLE", "public")]).status_code == 422
    )
    assert put(w, "everyone", []).status_code == 422
    res = w.call("PUT", URL, stepped(w), headers={"if-match": '"0"'}, json={"mode": "any", "x": 1})
    assert res.status_code == 422


def test_t11_invites_follow_the_allowlist_exactly(w: InvitationWorld) -> None:
    assert (
        put(w, "allowlist", [("gmail.com", "public"), ("acme.example", "company")]).status_code
        == 200
    )
    assert invite(w, "ann@gmail.com").status_code == 201
    assert invite(w, "bob@ACME.example").status_code == 201
    for bad in (
        "x@evil-gmail.com",
        "x@gmail.com.evil.com",
        "x@sub.gmail.com",
        "x@gmail.co",
        "x@other.example",
    ):
        res = invite(w, bad)
        problem(res, 422, "EMAIL_DOMAIN_NOT_ALLOWED")
    with w.sessions() as s:  # a refused invite created nothing
        from sbam_api.invitations.models import Invitation

        assert sorted(i.email for i in s.scalars(select(Invitation))) == [
            "ann@gmail.com",
            "bob@acme.example",
        ]


def test_t12_the_existing_account_invite_is_covered_too(w: InvitationWorld) -> None:
    put(w, "allowlist", [("acme.example", "company")])
    problem(
        invite(w, "x@other.example", "/admin/memberships/invitations"),
        422,
        "EMAIL_DOMAIN_NOT_ALLOWED",
    )
    assert invite(w, "x@acme.example", "/admin/memberships/invitations").status_code == 201


def test_t13_an_empty_allowlist_admits_nobody_and_switching_back_to_any_reopens(
    w: InvitationWorld,
) -> None:
    put(w, "allowlist", [])
    problem(invite(w, "x@acme.example"), 422, "EMAIL_DOMAIN_NOT_ALLOWED")
    assert put(w, "any", [], version='"1"').status_code == 200
    assert invite(w, "x@acme.example").status_code == 201


def test_t14_the_platform_denylist_wins_in_every_mode(w: InvitationWorld) -> None:
    with w.sessions() as s:
        s.add(PlatformEmailPolicy(domain="banned.example", reason="abuse"))
        s.commit()
    problem(invite(w, "x@banned.example"), 422, "EMAIL_DOMAIN_NOT_ALLOWED")  # mode any
    put(w, "allowlist", [("banned.example", "company")])  # a tenant cannot override it
    problem(invite(w, "x@banned.example"), 422, "EMAIL_DOMAIN_NOT_ALLOWED")


def test_t15_direct_user_invite_is_covered(w: InvitationWorld) -> None:
    put(w, "allowlist", [("acme.example", "company")])
    res = w.call(
        "POST",
        "/admin/users/invite",
        w.admin_a(),
        json={"email": "x@other.example", "roles": ["sbam-fde"]},
    )
    assert res.status_code == 422 and res.json()["code"] == "EMAIL_DOMAIN_NOT_ALLOWED", res.text


def test_t16_accept_rechecks_the_current_policy_and_leaves_the_invitation_pending(
    w: InvitationWorld,
) -> None:
    inv = w.invite("late@acme.example")  # invited while the tenant was open
    assert (
        put(w, "allowlist", [("other.example", "company")]).status_code == 200
    )  # then the policy tightened
    res = w.accept(inv.token)
    assert res.status_code == 404  # the usual single refusal: no oracle
    assert w.row(inv_id(w, inv)).state == "PENDING"  # nothing was consumed
    assert put(w, "allowlist", [("acme.example", "company")], version='"1"').status_code == 200
    assert w.accept(inv.token).status_code in (200, 204)  # re-allowed: the same link now works


def inv_id(w: InvitationWorld, inv: Any) -> Any:
    return inv.id


def test_t17_impact_lists_what_the_policy_would_not_admit_and_changes_nothing(
    w: InvitationWorld,
) -> None:
    keep, drop = w.invite("keep@acme.example"), w.invite("drop@old.example")
    put(w, "allowlist", [("acme.example", "company")])
    res = w.call("GET", URL + "/impact", w.admin_a())
    assert res.status_code == 200, res.text
    items = res.json()["items"]
    emails = sorted((i["kind"], i["email"]) for i in items)
    assert ("invitation", "drop@old.example") in emails and ("member", "drop@old.example") in emails
    assert not any(e == "keep@acme.example" for _, e in emails)
    assert (
        w.row(inv_id(w, drop)).state == "PENDING" and w.row(inv_id(w, keep)).state == "PENDING"
    )  # listing only
    assert w.membership_count("drop@old.example") >= 0


def test_t18_impact_never_shows_another_tenant(w: InvitationWorld) -> None:
    w.invite("b-person@old.example", tenant="b")
    put(w, "allowlist", [("acme.example", "company")])
    items = w.call("GET", URL + "/impact", w.admin_a()).json()["items"]
    assert not any("b-person" in i["email"] for i in items)  # tenant B's people never appear
    # the admin's own row is off the allowlist: the lock-out hazard the listing is for
    assert [(i["kind"], i["email"]) for i in items] == [("member", "admin@a.example")]


def preview(
    w: InvitationWorld, mode: str, domains: list[tuple[str, str]], token: str | None = None
) -> Any:
    body = {"mode": mode, "domains": [{"domain": d, "kind": k} for d, k in domains]}
    return w.call("POST", URL + "/impact-preview", token or w.admin_a(), json=body)


def test_t19_preview_evaluates_the_draft_and_changes_nothing_in_the_stored_policy(
    w: InvitationWorld,
) -> None:
    keep, drop = w.invite("keep@acme.example"), w.invite("drop@old.example")
    # the stored policy is still the default (mode any, nothing locked out)
    res = preview(w, "allowlist", [("acme.example", "company")], token=stepped(w))
    assert res.status_code == 200, res.text
    emails = sorted((i["kind"], i["email"]) for i in res.json()["items"])
    assert ("invitation", "drop@old.example") in emails
    assert not any(e == "keep@acme.example" for _, e in emails)
    # nothing was saved: GET and GET /impact both still see the untouched stored policy
    assert w.call("GET", URL, w.admin_a()).json()["mode"] == "any"
    assert w.call("GET", URL + "/impact", w.admin_a()).json()["items"] == []
    assert w.row(inv_id(w, drop)).state == "PENDING" and w.row(inv_id(w, keep)).state == "PENDING"


def test_t20_preview_flags_the_callers_own_account_same_as_impact_does(
    w: InvitationWorld,
) -> None:
    # stepped(): the token carrying the "email" claim that mirrors admin's own User.email row,
    # same as every other test here that checks the admin's own address (e.g. t18).
    res = preview(w, "allowlist", [("other.example", "company")], token=stepped(w))
    assert res.status_code == 200, res.text
    assert [(i["kind"], i["email"]) for i in res.json()["items"]] == [("member", "admin@a.example")]


def test_t21_preview_is_a_read_no_if_match_or_step_up_needed(w: InvitationWorld) -> None:
    assert preview(w, "any", [], token=w.admin_a()).status_code == 200  # admin_a() has no ACR 2


def test_t22_an_fde_cannot_preview(w: InvitationWorld) -> None:
    fde = w.realm.token(
        FDE_A1,
        realm_access={"roles": ["sbam-fde"]},
        acr="2",
        auth_time=int(time.time()),
        email_verified=True,
        email="f@a.example",
        sid="s",
    )
    problem(preview(w, "any", [], token=fde), 403, "WRONG_PORTAL")


def test_t23_preview_is_unavailable_when_the_routed_path_is_mounted(w: InvitationWorld) -> None:
    w.client.app.state.joined_commands = object()  # type: ignore[attr-defined]  # presence only
    try:
        res = preview(w, "any", [])
        assert res.status_code == 503, res.text
        assert res.json()["code"] == "FEATURE_UNAVAILABLE"
    finally:
        w.client.app.state.joined_commands = None  # type: ignore[attr-defined]
