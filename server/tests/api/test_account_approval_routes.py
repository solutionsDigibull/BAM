# ruff: noqa: E501
"""Account-approval routes (intent/confirm): the real app and auth, a stand-in for the joined command that runs the
business step on a real session. Proves the trust boundary of the ROUTE: acr 2 before any work, the tenant/role/actor
are server-set, a missing keyring or runtime fails closed, the code never reaches a response or a log, every outcome
maps to one fixed answer. The service itself is proven on PostgreSQL (test_approval_service_postgres).
"""

import logging
import os
import stat
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from invitations_harness import InvitationWorld
from sbam_api.core.auth import CurrentUser
from sbam_api.identity import approval_router
from sbam_api.identity.approval_keyring import (
    ApprovalKeysUnavailableError,
    keyring_from_env,
    load_keyring,
)
from sbam_api.identity.approval_otp import ApprovalKeyring
from sbam_api.identity.approval_service import Outcome, Result
from test_auth import ADMIN_A, TENANT_A, TENANT_B
from test_projects import ADMIN

KEYS = ApprovalKeyring({1: b"\x01" * 32}, active=1)
KEY = "idem-key-0001"


@pytest.fixture
def w(tmp_path: Path) -> Iterator[InvitationWorld]:
    world = InvitationWorld(tmp_path)
    from sbam_api.identity.approval_models import AccountApproval
    from sbam_api.identity.provisioning_models import ProvisioningOperation

    for table in (AccountApproval.__table__, ProvisioningOperation.__table__):
        table.create(world.sessions.kw["bind"], checkfirst=True)  # type: ignore[attr-defined]
    world.client.app.state.approval_keyring = KEYS  # type: ignore[attr-defined]
    world.client.app.state.joined_commands = object()  # type: ignore[attr-defined]  # presence only: run_joined is replaced
    yield world
    world.client.close()


@pytest.fixture
def fake_joined(monkeypatch: pytest.MonkeyPatch, w: InvitationWorld) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def run(
        runtime: object,
        user: CurrentUser,
        fn: Any,
        *,
        command: str,
        payload: Any,
        key: str | None,
        **kw: Any,
    ) -> Any:
        calls.append({"command": command, "payload": payload, "key": key, "user": user})
        with w.sessions() as session:
            value = fn(session)
            session.commit()
            return value

    monkeypatch.setattr(approval_router, "run_joined", run)
    return calls


def fresh(w: InvitationWorld, **over: Any) -> str:
    claims: dict[str, Any] = {
        "acr": "2",
        "auth_time": int(time.time()),
        "email": "admin@example.test",
        "email_verified": True,
        "sid": "sid-1",
        **ADMIN,
        **over,
    }
    return w.realm.token(ADMIN_A, **claims)


def post(
    w: InvitationWorld,
    token: str | None,
    body: dict[str, Any] | None = None,
    key: str | None = KEY,
    path: str = "/admin/account-approvals",
) -> Any:
    headers = {"idempotency-key": key} if key else {}
    return w.call(
        "POST",
        path,
        token,
        json=body or {"purpose": "CREATE", "target_email": "new.admin@example.test"},
        headers=headers,
    )


def test_route01_insufficient_assurance_is_the_step_up_401_before_any_database_work(
    w: InvitationWorld, fake_joined: list[Any]
) -> None:
    for token in (
        fresh(w, acr="1"),
        fresh(w, auth_time=int(time.time()) - 3600),
        fresh(w, email_verified=False),
    ):
        res = post(w, token)
        assert (
            res.status_code == 401
            and "insufficient_user_authentication" in res.headers["www-authenticate"]
        )
    assert fake_joined == []  # no joined command was even opened


def test_route02_the_tenant_role_and_actor_are_server_set_and_never_client_supplied(
    w: InvitationWorld, fake_joined: list[Any]
) -> None:
    for extra in (
        {"tenant_id": str(uuid.uuid4())},
        {"target_role": "super-admin"},
        {"actor_id": str(uuid.uuid4())},
    ):
        res = post(
            w, fresh(w), {"purpose": "CREATE", "target_email": "new.admin@example.test", **extra}
        )
        assert res.status_code == 422
    assert fake_joined == []
    res = post(w, fresh(w))
    assert res.status_code == 201, res.text
    [call] = fake_joined
    assert call["command"] == "account_approval_request" and call["key"] == KEY + ":request"
    assert (
        call["payload"]["tenant_id"] == str(TENANT_A)
        and call["payload"]["target_role"] == "sbam-admin"
    )


def test_route03_fail_closed_without_an_idempotency_key_a_keyring_or_the_joined_runtime(
    w: InvitationWorld, fake_joined: list[Any]
) -> None:
    assert post(w, fresh(w), key=None).status_code == 400
    assert post(w, fresh(w), key="short").status_code == 400
    app = w.client.app
    ring = app.state.approval_keyring  # type: ignore[attr-defined]
    app.state.approval_keyring = None  # type: ignore[attr-defined]
    os.environ.pop("SBAM_APPROVAL_KEYS_DIR", None)
    try:
        assert post(w, fresh(w)).status_code == 503  # no readable keys: fail closed, no detail
    finally:
        app.state.approval_keyring = ring  # type: ignore[attr-defined]
    app.state.joined_commands = None  # type: ignore[attr-defined]
    assert post(w, fresh(w)).status_code == 503
    assert fake_joined == []


@pytest.mark.parametrize(
    ("outcome", "status"),
    [
        (Outcome.REJECTED, 400),
        (Outcome.LOCKED, 423),
        (Outcome.EXPIRED, 410),
        (Outcome.THROTTLED, 429),
        (Outcome.CONFLICT, 409),
        (Outcome.REFUSED, 404),
        (Outcome.CONCEALED, 404),
    ],
)
def test_route04_each_confirm_outcome_is_one_fixed_answer_and_the_code_is_never_echoed(
    w: InvitationWorld,
    monkeypatch: pytest.MonkeyPatch,
    outcome: Outcome,
    status: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    journal: list[Any] = []

    def run(*a: Any, **k: Any) -> Result:
        journal.append((a[2:], k))  # everything the command journal would be handed
        return Result(outcome, uuid.uuid4())

    monkeypatch.setattr(approval_router, "run_joined", run)
    caplog.set_level(logging.DEBUG)
    res = post(
        w,
        fresh(w),
        {"code": "424242"},
        path=f"/admin/account-approvals/{uuid.uuid4()}/confirm",
        key=None,
    )
    assert res.status_code == status
    assert "424242" not in res.text and "424242" not in caplog.text
    assert journal and journal[0][1]["command"] == "account_approval_confirm"
    assert "424242" not in repr(journal)  # the journal carries the approval id only
    if outcome is Outcome.THROTTLED:
        assert res.headers["retry-after"] == "3600"


def test_route05_consumed_returns_the_operation_and_a_replay_returns_none(
    w: InvitationWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    op = uuid.uuid4()
    for operation in (op, None):
        monkeypatch.setattr(
            approval_router,
            "run_joined",
            lambda *a, _o=operation, **k: Result(Outcome.CONSUMED, uuid.uuid4(), _o),
        )
        res = post(
            w,
            fresh(w),
            {"code": "123456"},
            path=f"/admin/account-approvals/{uuid.uuid4()}/confirm",
            key=None,
        )
        assert res.status_code == 200 and res.json() == {
            "state": "CONSUMED",
            "operation_id": str(operation) if operation else None,
        }


def test_route06_a_malformed_code_is_a_422_that_does_not_echo_it_and_the_payload_never_holds_it(
    w: InvitationWorld, fake_joined: list[Any]
) -> None:
    path = f"/admin/account-approvals/{uuid.uuid4()}/confirm"
    for bad in ("12345", "1234567", "abcdef", "12 456"):
        res = post(w, fresh(w), {"code": bad}, path=path, key=None)
        assert res.status_code == 422 and bad not in res.text
    assert fake_joined == []
    post(w, fresh(w), {"code": "654321"}, path=path, key=None)
    assert (
        "654321" not in repr(fake_joined[0]["payload"])
        and fake_joined[0]["command"] == "account_approval_confirm"
    )


def test_route07_the_keyring_loader_refuses_unsafe_or_malformed_keys(tmp_path: Path) -> None:
    good = "ab" * 32
    key = tmp_path / "otp_hmac_key"
    key.write_text(good)
    key.chmod(0o640)
    with pytest.raises(ApprovalKeysUnavailableError):
        load_keyring(tmp_path, 1)  # group-readable: refused
    key.chmod(0o600)
    assert load_keyring(tmp_path, 1).active == 1
    for bad in ("zz" * 32, "ab" * 31, "", good + "00"):
        key.write_text(bad)
        with pytest.raises(ApprovalKeysUnavailableError):
            load_keyring(tmp_path, 1)
    key.write_text(good)
    prev = tmp_path / "otp_hmac_key_previous"
    prev.write_text(good)
    prev.chmod(0o600)
    with pytest.raises(ApprovalKeysUnavailableError):
        load_keyring(tmp_path, 2)  # the same key under two versions is a rotation mistake
    prev.write_text("cd" * 32)
    ring = load_keyring(tmp_path, 2)
    assert ring.key(2) == bytes.fromhex(good) and ring.key(1) == bytes.fromhex("cd" * 32)
    with pytest.raises(ApprovalKeysUnavailableError):
        load_keyring(tmp_path / "missing", 1)
    assert stat.S_IMODE(key.stat().st_mode) == 0o600  # the loader never alters the files
    assert (
        keyring_from_env(
            {"SBAM_APPROVAL_KEYS_DIR": str(tmp_path), "SBAM_APPROVAL_KEY_VERSION": "2"}
        ).active
        == 2
    )
    with pytest.raises(ApprovalKeysUnavailableError):
        keyring_from_env(
            {"SBAM_APPROVAL_KEYS_DIR": str(tmp_path), "SBAM_APPROVAL_KEY_VERSION": "x"}
        )


def test_route08_an_intent_issued_before_a_rotation_still_verifies_for_one_ttl_then_not(
    tmp_path: Path,
) -> None:
    from datetime import UTC, datetime, timedelta

    from sbam_api.identity.approval_otp import (
        ApprovalBinding,
        ApprovalDecision,
        issue_versioned,
        verify_versioned,
    )
    from sbam_contracts.account_approval import ApprovalState, PrivilegedAccountIntent

    old, new = "ab" * 32, "cd" * 32
    key, prev = tmp_path / "otp_hmac_key", tmp_path / "otp_hmac_key_previous"
    key.write_text(old)
    key.chmod(0o600)
    now = datetime.now(UTC)
    intent = PrivilegedAccountIntent(
        purpose="CREATE",
        target_email="new.admin@example.test",
        target_role="sbam-admin",
        tenant_id=uuid.uuid4(),
    )
    intent_id = uuid.uuid4()
    issued = issue_versioned(
        load_keyring(tmp_path, 1),
        intent_id,
        "sub-1",
        "sid-1",
        intent,
        now,
        approval_email="admin@example.test",
    )
    assert issued.key_version == 1
    binding = ApprovalBinding(
        intent_id, "sub-1", "sid-1", "admin@example.test", intent, issued.issued.binding.expires_at
    )

    def check(ring: ApprovalKeyring) -> ApprovalDecision | None:
        return verify_versioned(
            ring,
            1,
            binding,
            issued.issued.digest,
            ApprovalDecision(),
            actor_sub="sub-1",
            actor_session_id="sid-1",
            approval_email="admin@example.test",
            code=issued.issued.code,
            now=now + timedelta(minutes=1),
        )

    key.write_text(
        new
    )  # rotation step 1: the new key is active as version 2, the old one is `previous`
    prev.write_text(old)
    prev.chmod(0o600)
    rotated = load_keyring(tmp_path, 2)
    assert rotated.active == 2
    decision = check(rotated)
    assert decision is not None and decision.accepted and decision.state is ApprovalState.CONSUMED
    again = issue_versioned(
        rotated, uuid.uuid4(), "sub-1", "sid-1", intent, now, approval_email="admin@example.test"
    )
    assert again.key_version == 2  # new intents sign with the new key
    prev.unlink()  # rotation step 2, after one TTL: the old key is retired and its intents conceal
    assert check(load_keyring(tmp_path, 2)) is None


def test_route09_another_tenants_admin_with_fresh_assurance_gets_the_one_concealed_404(
    w: InvitationWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real service behind the route on a real session: tenant A's admin asks, tenant B's admin (acr 2, verified)
    cannot confirm, learn or charge it; the intent is still PENDING and uncharged for its owner."""
    from sbam_api.identity.approval_models import AccountApproval
    from test_projects import ADMIN_B

    def run(runtime: object, user: CurrentUser, fn: Any, **_: Any) -> Any:
        with w.sessions() as session:
            value = fn(session)
            session.commit()
            return value

    monkeypatch.setattr(approval_router, "run_joined", run)
    sent: list[str] = []
    monkeypatch.setattr(
        approval_router,
        "code_sender",
        lambda *a, **k: lambda approval, to, code, expires: sent.append(code.get_secret_value()),
    )
    issued = post(w, fresh(w))
    assert issued.status_code == 201, issued.text
    approval = issued.json()["approval_id"]
    other = w.realm.token(
        ADMIN_B,
        tenant_id=[str(TENANT_B)],
        acr="2",
        auth_time=int(time.time()),
        email="b@example.test",
        email_verified=True,
        sid="sid-b",
        **ADMIN,
    )
    res = post(
        w, other, {"code": sent[0]}, path=f"/admin/account-approvals/{approval}/confirm", key=None
    )
    assert res.status_code == 404 and res.json()["code"] == "NOT_FOUND"
    with w.sessions() as s:
        row = s.get(AccountApproval, uuid.UUID(approval))
        assert row is not None and (row.state, row.attempts) == ("PENDING", 0)
    ok = post(
        w,
        fresh(w),
        {"code": sent[0]},
        path=f"/admin/account-approvals/{approval}/confirm",
        key=None,
    )
    assert ok.status_code == 200 and ok.json()["state"] == "CONSUMED"  # the owner is unaffected
