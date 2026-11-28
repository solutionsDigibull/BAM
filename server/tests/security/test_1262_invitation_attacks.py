"""#1262 invitation attack tests (ADR 0048, E-SMTP): token enumeration, replay, expiry and consumed
tokens, timing, concurrent acceptance, cross-tenant access and secret handling.

They run against the real app and SQL on SQLite (`tests/invitations_harness.py`, the fixtures in
`tests/conftest.py`): no Docker. The invitation email is asserted against the BAM `email_outbox`
(the queued row), never a mail catcher.

Test IDs T01..T12 are the attack-matrix names from the security review. A failure is a finding:
record it in docs/security/chaos-findings.md with severity, test ID and root cause.

Limits of this world, said plainly:
  * SQLite here is one shared connection, so requests are serialised. T12c proves the single-winner
    outcome and the audit/membership counts, NOT the race itself. The race on the `UPDATE ...
    WHERE state = 'PENDING' RETURNING` is proved on PostgreSQL, in
    tests/unit/test_1262_invitation_race_pg.py.
  * Accepts are per-address rate limited (10 a minute by default). Tests that need many accepts
    use a world with a high limit, so they exercise the thing under test, not the limiter.
"""

import hashlib
import json
import secrets
import statistics
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from invitations_harness import InvitationWorld, Invite
from sbam_api.audit.models import AuditLog
from sbam_api.email.models import EmailOutbox
from sbam_api.invitations import tokens
from sbam_api.invitations.config import InvitationConfig
from sbam_api.invitations.models import Invitation
from sbam_contracts.api import API_BASE
from sbam_contracts.email_outbox import EmailKind, OutboxState
from sbam_contracts.invitations import TOKEN_PATTERN
from sqlalchemy import select
from test_auth import TENANT_A, TENANT_B

ACCEPT = f"{API_BASE}/invitations/accept"
VOLATILE = {"correlation_id", "instance", "request_id", "trace_id"}


@pytest.fixture
def loose(tmp_path: Path) -> Iterator[InvitationWorld]:
    """A world whose limiters do not get in the way of what a test is probing."""
    world = InvitationWorld(
        tmp_path,
        InvitationConfig(accept_per_minute=1_000_000, create_per_hour=1_000_000),
    )
    yield world
    world.client.close()


def shape(res: Any) -> tuple[int, str, dict[str, Any]]:
    """What a caller can observe: status, content type, and the body minus per-request ids."""
    body = {k: v for k, v in res.json().items() if k not in VOLATILE}
    return res.status_code, res.headers.get("content-type", ""), body


def revoke(world: InvitationWorld, inv: Invite, version: str = '"1"') -> Any:
    return world.call(
        "POST",
        f"/admin/invitations/{inv.id}/revoke",
        world.admin_a(),
        headers={"If-Match": version},
    )


def outbox_for(world: InvitationWorld, invitation_id: uuid.UUID) -> list[EmailOutbox]:
    with world.sessions() as s:
        return list(
            s.scalars(
                select(EmailOutbox)
                .where(EmailOutbox.idempotency_key.startswith(f"invitation:{invitation_id}:"))
                .order_by(EmailOutbox.idempotency_key)
            )
        )


# --- T00: the invitation email is queued in the BAM outbox ---------------------------------------


def test_1262_t00_create_queues_exactly_one_invitation_email_in_the_outbox(
    invitation_world: InvitationWorld,
) -> None:
    inv = invitation_world.invite("queued@example.com")

    [row] = outbox_for(invitation_world, inv.id)

    assert row.kind == EmailKind.INVITATION and row.template == "invitation"
    assert row.to_email == "queued@example.com" and row.tenant_id == TENANT_A
    assert row.state == OutboxState.PENDING and row.attempt_count == 0
    assert row.idempotency_key == f"invitation:{inv.id}:send:0"
    assert row.context is not None
    assert row.context["accept_url"].endswith(f"?token={inv.token}")
    with invitation_world.sessions() as s:
        stored = s.get(Invitation, inv.id)
    assert stored is not None and stored.token_hash == tokens.hash_token(inv.token)


# --- T01: token enumeration -----------------------------------------------------------------------


def test_1262_t01_every_refusal_is_the_same_404(loose: InvitationWorld) -> None:
    """Unknown, malformed, expired, consumed and revoked tokens: one indistinguishable answer."""
    expired = loose.invite("expired@example.com")
    loose.expire_invitation(expired)
    consumed = loose.invite("consumed@example.com")
    loose.consume_invitation(consumed)
    revoked = loose.invite("revoked@example.com")
    assert revoke(loose, revoked).status_code == 200
    resent = loose.invite("resent@example.com")  # the old link dies when a new one is sent
    with loose.sessions() as s:
        row = s.get(Invitation, resent.id)
        assert row is not None and row.last_sent_at is not None
        row.last_sent_at = row.last_sent_at.replace(year=2020)  # past the resend cooldown
        s.commit()
    etag = loose.call("GET", f"/admin/invitations/{resent.id}", loose.admin_a()).headers["etag"]
    new_link = loose.call(
        "POST",
        f"/admin/invitations/{resent.id}/resend",
        loose.admin_a(),
        headers={"If-Match": etag},
    )
    assert new_link.status_code == 200, new_link.text

    answers = {
        "unknown": loose.accept(secrets.token_urlsafe(32)),
        "malformed": loose.accept("short"),
        "expired": loose.accept(expired.token),
        "consumed": loose.accept(consumed.token),
        "revoked": loose.accept(revoked.token),
        "superseded": loose.accept(resent.token),
    }

    shapes = {name: shape(res) for name, res in answers.items()}
    assert {s[0] for s in shapes.values()} == {404}, shapes
    first = next(iter(shapes.values()))
    assert all(s == first for s in shapes.values()), shapes


def test_1262_t01b_another_tenants_invitation_looks_missing_never_forbidden(
    invitation_world: InvitationWorld,
) -> None:
    w = invitation_world
    inv = w.invite("tenant-a-only@example.com")
    missing = w.call("GET", f"/admin/invitations/{uuid.uuid4()}", w.admin_b())
    baseline = shape(missing)

    for method, suffix, headers in (
        ("GET", "", {}),
        ("POST", "/resend", {"If-Match": '"1"'}),
        ("POST", "/revoke", {"If-Match": '"1"'}),
    ):
        res = w.call(method, f"/admin/invitations/{inv.id}{suffix}", w.admin_b(), headers=headers)
        assert shape(res) == baseline, (method, suffix, res.status_code)  # 404, never 403
    listed = w.call("GET", "/admin/invitations", w.admin_b()).json()["invitations"]
    assert str(inv.id) not in {i["id"] for i in listed}
    assert w.row(inv.id).state == "PENDING"  # nothing B did changed it


def test_1262_t01c_an_address_pending_in_another_tenant_is_not_disclosed(
    invitation_world: InvitationWorld,
) -> None:
    w = invitation_world
    w.invite("shared@example.com", tenant="a")

    res = w.call(
        "POST",
        "/admin/invitations",
        w.admin_b(),
        json={"email": "shared@example.com", "roles": ["sbam-fde"]},
    )

    assert res.status_code == 201, res.text  # not the 409 "already pending" of tenant A


# --- T02: replay / double accept ------------------------------------------------------------------


def test_1262_t02_replay_is_refused_and_changes_nothing(
    loose: InvitationWorld, membership_count: Callable[..., int]
) -> None:
    w = loose
    inv = w.invite("replay@example.com")
    assert w.accept(inv.token).status_code == 200

    for _ in range(3):
        assert w.accept(inv.token).status_code == 404

    assert w.row(inv.id).state == "ACCEPTED"
    assert w.membership_count("replay@example.com") == 1
    with w.sessions() as s:
        accepted = [a for a in s.scalars(select(AuditLog.action)) if a == "INVITATION_ACCEPTED"]
    assert len(accepted) == 1


# --- T05: expired and consumed acceptance ---------------------------------------------------------


def test_1262_t05_an_expired_token_is_refused_flips_to_expired_and_activates_nobody(
    loose: InvitationWorld,
) -> None:
    w = loose
    inv = w.invite("late@example.com")
    w.expire_invitation(inv)

    assert w.accept(inv.token).status_code == 404

    assert w.row(inv.id).state == "EXPIRED" and w.row(inv.id).accepted_at is None
    assert w.membership_count("late@example.com") == 0
    assert "INVITATION_EXPIRED" in w.audit_actions()
    revived = w.call(
        "POST", f"/admin/invitations/{inv.id}/resend", w.admin_a(), headers={"If-Match": '"2"'}
    )
    assert revived.status_code == 409  # an expired invitation cannot be resent back to life
    assert w.accept(inv.token).status_code == 404


def test_1262_t05b_a_consumed_token_cannot_be_used_again_or_revoked_into_activity(
    loose: InvitationWorld,
) -> None:
    w = loose
    inv = w.invite("done@example.com")
    w.consume_invitation(inv)

    assert w.accept(inv.token).status_code == 404
    assert revoke(w, inv, '"2"').status_code == 409  # only a pending invitation can be revoked
    assert w.row(inv.id).state == "ACCEPTED"
    assert w.membership_count("done@example.com") == 1


def test_1262_t05c_accepting_never_activates_the_same_address_in_another_tenant(
    loose: InvitationWorld,
) -> None:
    w = loose
    in_a = w.invite("both@example.com", tenant="a")
    w.invite("both@example.com", tenant="b")

    assert w.accept(in_a.token).status_code == 200

    assert w.membership_count("both@example.com", TENANT_A) == 1
    assert w.membership_count("both@example.com", TENANT_B) == 0


# --- T07: timing ----------------------------------------------------------------------------------


def test_1262_t07_the_compare_is_constant_time_and_the_lookup_is_by_hash() -> None:
    import inspect

    assert "compare_digest" in inspect.getsource(tokens.matches)
    # The token is never compared as text: the row is found by the hash of what was sent.
    assert tokens.hash_token("a" * 43) == hashlib.sha256(b"a" * 43).hexdigest()
    assert tokens.matches("x" * 43, tokens.hash_token("x" * 43))
    assert not tokens.matches("x" * 43, tokens.hash_token("y" * 43))


def test_1262_t07b_a_wrong_token_is_no_slower_for_sharing_a_prefix_with_a_real_one(
    loose: InvitationWorld,
) -> None:
    """The row is looked up by SHA-256, so a long shared prefix tells an attacker nothing. Medians
    of many requests with a generous margin; timing in a test process is noisy by nature."""
    real = loose.invite("timing@example.com").token
    lookalike = real[:-3] + ("AAA" if not real.endswith("AAA") else "BBB")

    def median(token: str, n: int = 80) -> float:
        samples = []
        for _ in range(n):
            t0 = time.perf_counter()
            assert loose.accept(token).status_code == 404
            samples.append(time.perf_counter() - t0)
        return statistics.median(samples)

    random_token = secrets.token_urlsafe(32)
    median(random_token, 10)  # warm up
    near, far = median(lookalike), median(random_token)
    assert near < far * 1.5 + 0.003, f"lookalike {near:.5f}s vs random {far:.5f}s"


# --- T08: secrets at rest and in responses --------------------------------------------------------


def test_1262_t08_the_token_and_its_hash_never_appear_in_a_response_or_an_audit_row(
    loose: InvitationWorld,
) -> None:
    w = loose
    inv = w.invite("secret@example.com")
    bodies = [
        w.call("GET", f"/admin/invitations/{inv.id}", w.admin_a()).text,
        w.call("GET", "/admin/invitations", w.admin_a()).text,
        w.accept(inv.token).text,
        w.accept(inv.token).text,
    ]
    digest = tokens.hash_token(inv.token)

    for body in bodies:
        assert inv.token not in body and digest not in body
    with w.sessions() as s:
        for audit in s.scalars(select(AuditLog)):
            blob = json.dumps(audit.after, default=str) + json.dumps(audit.before, default=str)
            assert inv.token not in blob and digest not in blob, audit.action
        row = s.get(Invitation, inv.id)
        assert row is not None
        assert row.token_hash == digest and len(digest) == 64 and row.token_hash != inv.token
        columns = {c.name: str(getattr(row, c.name)) for c in Invitation.__table__.columns}
        assert not [n for n, v in columns.items() if inv.token in v], columns


# --- T09: the accept budget -----------------------------------------------------------------------


def test_1262_t09_junk_attempts_use_up_the_per_address_budget_of_a_valid_token(
    invitation_world: InvitationWorld,
) -> None:
    """Finding F-1: the limit counts misses and hits alike, per peer address. From one address, as
    many junk tokens as the limit allows make the next attempt, a VALID one, a 429. Fine against a
    guesser; behind one proxy address it is one shared bucket for every invitee. The default was
    raised (120 a minute) and the proxy bucket documented in the router; the behaviour stays, so it
    is pinned here: change this test when the forwarded-IP decision is made."""
    w = invitation_world
    inv = w.invite("budget@example.com")
    limit = w.client.app.state.invitation_config.accept_per_minute  # type: ignore[attr-defined]

    for _ in range(limit):
        assert w.accept(secrets.token_urlsafe(32)).status_code == 404
    refused = w.accept(inv.token)

    assert refused.status_code == 429 and int(refused.headers["retry-after"]) >= 1
    assert w.row(inv.id).state == "PENDING"  # refused, not consumed


# --- T10: hostile accept bodies -------------------------------------------------------------------


HOSTILE: list[tuple[str, bytes]] = [
    ("empty", b""),
    ("null", b"null"),
    ("array", b"[]"),
    ("not-json", b"not json"),
    ("invalid-utf8", b"\xff\xfe\x00"),
    ("number", b'{"token": 123}'),
    ("short", b'{"token": "x"}'),
    ("extra-field", b'{"token": "' + b"A" * 43 + b'", "state": "ACCEPTED"}'),
    ("sql", b'{"token": "\' OR 1=1 --' + b"A" * 30 + b'"}'),
    ("too-long", b'{"token": "' + b"A" * 129 + b'"}'),
    ("one-megabyte", b'{"token": "' + b"A" * 1_000_000 + b'"}'),
]


@pytest.mark.parametrize(("name", "body"), HOSTILE, ids=[h[0] for h in HOSTILE])
def test_1262_t10_a_hostile_body_is_the_same_404_never_a_422_or_a_500(
    name: str, body: bytes, loose: InvitationWorld
) -> None:
    reference = shape(loose.accept(secrets.token_urlsafe(32)))
    res = loose.client.post(ACCEPT, content=body, headers={"content-type": "application/json"})

    assert res.status_code == 404, (name, res.status_code, res.text[:200])
    assert shape(res) == reference


# --- T12c: concurrent acceptance ------------------------------------------------------------------


def test_1262_t12c_twenty_parallel_accepts_leave_one_winner_one_membership_one_audit(
    loose: InvitationWorld,
) -> None:
    """Single-winner outcome. The rate limit is lifted (`loose`) so the 404s are the consumed row,
    not the limiter. SQLite serialises the requests, so the race itself is proved on PostgreSQL
    (tests/unit/test_1262_invitation_race_pg.py)."""
    w = loose
    inv = w.invite("race@example.com")
    with ThreadPoolExecutor(max_workers=20) as pool:
        statuses = list(pool.map(lambda _: w.accept(inv.token).status_code, range(20)))

    assert statuses.count(200) == 1 and statuses.count(404) == 19, statuses
    assert 429 not in statuses
    assert w.membership_count("race@example.com") == 1
    with w.sessions() as s:
        won = [a for a in s.scalars(select(AuditLog.action)) if a == "INVITATION_ACCEPTED"]
    assert len(won) == 1


def test_1262_t12d_the_token_shape_is_the_contracts_and_not_guessable() -> None:
    import re

    pattern = re.compile(TOKEN_PATTERN)
    issued = {tokens.new_token() for _ in range(500)}
    assert len(issued) == 500  # no repeats
    assert all(pattern.fullmatch(t) for t in issued)
    assert all(len(t) >= 43 for t in issued)  # 256 bits of randomness, url-safe base64
