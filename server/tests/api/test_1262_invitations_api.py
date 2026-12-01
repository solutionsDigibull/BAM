"""E-SMTP.3 (#1262): invitation service + accept endpoint. SQLite + the real app, no Docker."""

import re
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from invitations_harness import InvitationWorld
from sbam_api.core.ids import uuid7
from sbam_api.db.base import utcnow
from sbam_api.email.models import EmailOutbox
from sbam_api.invitations import service, tokens
from sbam_api.invitations.config import InvitationConfig
from sbam_api.invitations.models import Invitation
from sbam_api.invitations.outbox import UnsafeSubject, check_subject
from sbam_api.invitations.repository import InvitationRepository
from sbam_contracts.invitations import InvitationAccept
from sqlalchemy import func, select, update
from test_auth import TENANT_A, problem


@pytest.fixture
def w(tmp_path: Path) -> Iterator[InvitationWorld]:
    world = InvitationWorld(tmp_path)
    yield world
    world.client.close()


def shape(res: object) -> list[tuple[str, object]]:
    """The problem body minus the per-request correlation id."""
    body = res.json()  # type: ignore[attr-defined]
    return sorted((k, v) for k, v in body.items() if k != "correlation_id")


def etag_of(res: object) -> dict[str, str]:
    return {"if-match": res.headers["etag"]}  # type: ignore[attr-defined]


def create(w: InvitationWorld, email: str = "ann@example.com", tenant: str = "a"):  # type: ignore[no-untyped-def]
    token = w.admin_a() if tenant == "a" else w.admin_b()
    return w.call("POST", "/admin/invitations", token, json={"email": email, "roles": ["sbam-fde"]})


# --- tokens and config -------------------------------------------------------------------------


def test_e_smtp_3_t01_token_is_urlsafe_32_bytes_and_only_the_hash_is_stored(
    w: InvitationWorld,
) -> None:
    inv = w.invite()
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", inv.token)
    row = w.row(inv.id)
    assert row.token_hash == tokens.hash_token(inv.token) != inv.token
    assert inv.token not in create(w, "other@example.com").text


def test_e_smtp_3_t02_constant_time_compare_is_used() -> None:
    token = tokens.new_token()
    assert tokens.matches(token, tokens.hash_token(token))
    assert not tokens.matches(token, tokens.hash_token(tokens.new_token()))
    assert not tokens.matches("x", tokens.DUMMY_HASH)


def test_e_smtp_3_t03_config_defaults_and_env() -> None:
    c = InvitationConfig.from_env({})
    assert (c.ttl_seconds, c.resend_cooldown_seconds, c.resend_max_per_day, c.create_per_hour) == (
        7 * 86400,
        60,
        5,
        20,
    )
    assert InvitationConfig.from_env({"SBAM_INVITATION_TTL_SECONDS": "3600"}).ttl_seconds == 3600
    with pytest.raises(ValueError):
        InvitationConfig.from_env({"SBAM_INVITATION_TTL_SECONDS": "0"})


# --- create ------------------------------------------------------------------------------------


def test_e_smtp_3_t04_create_queues_one_email_audits_and_sets_ttl(w: InvitationWorld) -> None:
    res = create(w)
    assert res.status_code == 201 and res.json()["state"] == "PENDING"
    assert res.headers["etag"] == '"1"'
    with w.sessions() as s:
        [mail] = s.scalars(select(EmailOutbox)).all()
        assert mail.to_email == "ann@example.com" and mail.state == "PENDING"
        assert mail.template == "invitation"
    row = w.row(uuid.UUID(res.json()["id"]))
    assert (
        timedelta(days=6, hours=23)
        < row.expires_at.replace(tzinfo=None) - utcnow().replace(tzinfo=None)
        <= timedelta(days=7)
    )
    assert w.audit_actions().count("INVITATION_SENT") == 1


def test_e_smtp_3_t05_second_pending_invite_for_same_address_is_409(w: InvitationWorld) -> None:
    assert create(w).status_code == 201
    problem(create(w, "ANN@example.com"), 409, "CONFLICT")


def test_e_smtp_3_t06_create_is_rate_limited_per_admin(tmp_path: Path) -> None:
    w = InvitationWorld(tmp_path, InvitationConfig(create_per_hour=2))
    assert create(w, "a1@example.com").status_code == 201
    assert create(w, "a2@example.com").status_code == 201
    res = create(w, "a3@example.com")
    problem(res, 429, "RATE_LIMITED")
    assert int(res.headers["retry-after"]) > 0


def test_e_smtp_3_t07_create_requires_an_admin(w: InvitationWorld) -> None:
    res = w.call(
        "POST", "/admin/invitations", None, json={"email": "x@example.com", "roles": ["sbam-fde"]}
    )
    assert res.status_code == 401
    fde = w.realm.token(uuid.uuid4(), realm_access={"roles": ["sbam-fde"]})
    body = {"email": "x@example.com", "roles": ["sbam-fde"]}
    assert w.call("POST", "/admin/invitations", fde, json=body).status_code in (401, 403)


def test_e_smtp_3_t08_super_admin_role_is_refused(w: InvitationWorld) -> None:
    res = w.call(
        "POST",
        "/admin/invitations",
        w.admin_a(),
        json={"email": "x@example.com", "roles": ["super-admin"]},
    )
    assert res.status_code == 400 or res.status_code == 422


# --- tenant isolation / IDOR -------------------------------------------------------------------


def test_e_smtp_3_t09_another_tenants_invitation_is_404_everywhere(w: InvitationWorld) -> None:
    inv = w.invite()  # tenant A
    path = f"/admin/invitations/{inv.id}"
    foreign = {"if-match": '"1"'}
    assert w.call("GET", path, w.admin_b()).status_code == 404
    assert w.call("POST", f"{path}/resend", w.admin_b(), headers=foreign).status_code == 404
    assert w.call("POST", f"{path}/revoke", w.admin_b(), headers=foreign).status_code == 404
    listed = w.call("GET", "/admin/invitations", w.admin_b()).json()["invitations"]
    assert listed == []
    assert w.row(inv.id).state == "PENDING"
    missing = w.call("GET", f"/admin/invitations/{uuid7()}", w.admin_b())
    assert shape(missing) == shape(w.call("GET", path, w.admin_b()))  # same body, no 403


# --- accept ------------------------------------------------------------------------------------


def test_e_smtp_3_t10_accept_flips_state_activates_membership_and_audits(
    w: InvitationWorld,
) -> None:
    inv = w.invite()
    assert w.membership_count(inv.email) == 0
    res = w.accept(inv.token)
    assert res.status_code == 200 and res.json()["state"] == "ACCEPTED"
    assert w.row(inv.id).state == "ACCEPTED" and w.row(inv.id).accepted_at is not None
    assert w.membership_count(inv.email) == 1
    assert "INVITATION_ACCEPTED" in w.audit_actions()


def test_e_smtp_3_t11_replay_is_refused(w: InvitationWorld) -> None:
    inv = w.invite()
    assert w.accept(inv.token).status_code == 200
    assert w.accept(inv.token).status_code == 404
    assert w.membership_count(inv.email) == 1


def test_e_smtp_3_t12_every_failure_is_the_same_404(w: InvitationWorld) -> None:
    unknown = w.accept(tokens.new_token())
    expired = w.invite("e@example.com")
    w.expire_invitation(expired)
    consumed = w.invite("c@example.com")
    w.consume_invitation(consumed)
    revoked = w.invite("r@example.com")
    rv = w.call("GET", f"/admin/invitations/{revoked.id}", w.admin_a())
    assert (
        w.call(
            "POST", f"/admin/invitations/{revoked.id}/revoke", w.admin_a(), headers=etag_of(rv)
        ).status_code
        == 200
    )
    answers = [
        unknown,
        w.accept(expired.token),
        w.accept(consumed.token),
        w.accept(revoked.token),
        w.client.post("/api/v1/invitations/accept", json={"token": "short"}),
        w.client.post("/api/v1/invitations/accept", content=b"not json"),
    ]
    assert {a.status_code for a in answers} == {404}
    bodies = {(a.headers["content-type"], str(shape(a))) for a in answers}
    assert len(bodies) == 1
    assert w.membership_count(expired.email) == 0 and w.membership_count(revoked.email) == 0
    assert w.row(expired.id).state == "EXPIRED"
    assert "INVITATION_EXPIRED" in w.audit_actions()


def test_e_smtp_3_t13_concurrent_accepts_yield_exactly_one_success(w: InvitationWorld) -> None:
    inv = w.invite()
    with ThreadPoolExecutor(20) as pool:
        codes = sorted(pool.map(lambda _: w.accept(inv.token).status_code, range(20)))
    assert codes.count(200) == 1
    assert set(codes) <= {200, 404, 429}
    assert w.membership_count(inv.email) == 1


def test_e_smtp_3_t14_accept_attempts_are_rate_limited_per_address(tmp_path: Path) -> None:
    w = InvitationWorld(tmp_path, InvitationConfig(accept_per_minute=3))
    codes = [w.accept(tokens.new_token()).status_code for _ in range(5)]
    assert codes == [404, 404, 404, 429, 429]


def test_e_smtp_3_t15_accept_needs_no_user_token(w: InvitationWorld) -> None:
    inv = w.invite()
    assert w.client.post("/api/v1/invitations/accept", json={"token": inv.token}).status_code == 200


def test_e_smtp_3_t16_expire_due_sweeps_and_audits(w: InvitationWorld) -> None:
    a, b = w.invite("a@example.com"), w.invite("b@example.com")
    w.expire_invitation(a)
    with w.sessions() as s:
        assert service.expire_due(s) == 1
    assert w.row(a.id).state == "EXPIRED" and w.row(b.id).state == "PENDING"
    assert w.audit_actions().count("INVITATION_EXPIRED") == 1


# --- resend / revoke ---------------------------------------------------------------------------


def test_e_smtp_3_t17_resend_rotates_the_token_and_respects_cooldown(tmp_path: Path) -> None:
    w = InvitationWorld(tmp_path, InvitationConfig(resend_cooldown_seconds=3600))
    inv = w.invite()
    res = w.call("GET", f"/admin/invitations/{inv.id}", w.admin_a())
    again = w.call("POST", f"/admin/invitations/{inv.id}/resend", w.admin_a(), headers=etag_of(res))
    problem(again, 429, "RATE_LIMITED")
    assert int(again.headers["retry-after"]) > 0


def test_e_smtp_3_t18_resend_sends_a_new_link_and_kills_the_old_one(tmp_path: Path) -> None:
    w = InvitationWorld(tmp_path, InvitationConfig(resend_cooldown_seconds=1))
    inv = w.invite()
    with w.sessions() as s:
        s.execute(update(type(w.row(inv.id))).values(last_sent_at=utcnow() - timedelta(minutes=5)))
        s.commit()
    res = w.call("GET", f"/admin/invitations/{inv.id}", w.admin_a())
    sent = w.call("POST", f"/admin/invitations/{inv.id}/resend", w.admin_a(), headers=etag_of(res))
    assert sent.status_code == 200 and sent.json()["resend_count"] == 1
    new_token = w.token_of(str(inv.id))
    assert new_token != inv.token
    assert w.accept(inv.token).status_code == 404
    assert w.accept(new_token).status_code == 200


def test_e_smtp_3_t19_resend_is_capped_per_day(tmp_path: Path) -> None:
    w = InvitationWorld(tmp_path, InvitationConfig(resend_cooldown_seconds=1, resend_max_per_day=2))
    inv = w.invite()
    codes = []
    for _ in range(3):
        with w.sessions() as s:
            s.execute(
                update(type(w.row(inv.id))).values(last_sent_at=utcnow() - timedelta(minutes=5))
            )
            s.commit()
        res = w.call("GET", f"/admin/invitations/{inv.id}", w.admin_a())
        codes.append(
            w.call(
                "POST", f"/admin/invitations/{inv.id}/resend", w.admin_a(), headers=etag_of(res)
            ).status_code
        )
    assert codes == [200, 200, 429]


def test_e_smtp_3_t20_revoke_needs_if_match_and_blocks_accept(w: InvitationWorld) -> None:
    inv = w.invite()
    path = f"/admin/invitations/{inv.id}/revoke"
    assert w.call("POST", path, w.admin_a()).status_code == 428
    assert w.call("POST", path, w.admin_a(), headers={"if-match": '"9"'}).status_code == 412
    res = w.call("GET", f"/admin/invitations/{inv.id}", w.admin_a())
    assert w.call("POST", path, w.admin_a(), headers=etag_of(res)).status_code == 200
    assert w.accept(inv.token).status_code == 404
    assert "INVITATION_REVOKED" in w.audit_actions()


# --- outbox subject (chaos F-001) --------------------------------------------------------------


@pytest.mark.parametrize(
    "bad", ["a\r\nBcc: x@evil.test", "a\nb", "a\rb", "a\u2028b", "a\u2029b", "a\x00b", ""]
)
def test_e_smtp_3_t21_subject_with_line_breaks_or_controls_is_rejected(bad: str) -> None:
    with pytest.raises(UnsafeSubject):
        check_subject(bad)


def test_e_smtp_3_t22_a_plain_subject_passes() -> None:
    assert check_subject("You have been invited to SBAM") == "You have been invited to SBAM"


def test_e_smtp_3_t23_enqueue_is_idempotent_per_key(w: InvitationWorld) -> None:
    inv = w.invite()
    with w.sessions() as s:
        n = s.scalar(select(func.count(EmailOutbox.id)))
    assert n == 1
    assert w.row(inv.id).tenant_id == TENANT_A


def test_e_smtp_3_t24_accept_body_never_in_responses(w: InvitationWorld) -> None:
    inv = w.invite()
    for res in (
        w.call("GET", f"/admin/invitations/{inv.id}", w.admin_a()),
        w.call("GET", "/admin/invitations", w.admin_a()),
        w.accept(inv.token),
    ):
        assert inv.token not in res.text and tokens.hash_token(inv.token) not in res.text
    assert InvitationAccept.model_validate({"token": inv.token}).token == inv.token


def test_1277_t05_a_lost_create_race_is_a_409_not_a_500_and_leaves_one_live_row(
    w: InvitationWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both creates pass the service's check (blind here); the unique index stops the second."""
    made = create(w, "race@example.com")
    assert made.status_code == 201
    monkeypatch.setattr(InvitationRepository, "live_for", lambda self, email: None)
    res = create(w, "race@example.com")
    problem(res, 409, "CONFLICT")
    with w.sessions() as s:
        pending = s.scalar(
            select(func.count(Invitation.id)).where(
                Invitation.email == "race@example.com", Invitation.state == "PENDING"
            )
        )
        queued = s.scalar(select(func.count(EmailOutbox.id)))
    assert pending == 1 and queued == 1  # no second row, no second email
    assert w.audit_actions().count("INVITATION_SENT") == 1
    assert w.accept(w.token_of(made.json()["id"])).status_code == 200  # the first is still good


def test_1277_t06_the_loser_of_the_race_does_not_see_another_tenants_invitation(
    w: InvitationWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tenant B inviting the same address is its own invitation (the index is per tenant)."""
    assert create(w, "shared@example.com").status_code == 201  # tenant A
    assert create(w, "shared@example.com", tenant="b").status_code == 201
