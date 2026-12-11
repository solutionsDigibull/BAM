# ruff: noqa: F811, E501
"""Account-approval ROUTES through the REAL joined command adapter, real central authority and real restricted
tenant COMMAND logins (routing ON, no fake adapter): intent writes the digest, queues the code and journals; confirm
consumes under the lock and creates one operation; a refused attempt still COMMITS its charge; a revoked session or a
low-assurance token writes nothing."""

import time
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sbam_api.identity.approval_otp import ApprovalKeyring
from test_db_routing_on_postgres import (  # noqa: F401
    ADMIN_A,
    ADMIN_B,
    TENANT_A,
    TENANT_B,
    World,
    _gated,
    world,
)
from test_joined_route_postgres import _enroll, _runtime, _token

KEYS = ApprovalKeyring({1: b"\x07" * 32}, active=1)
BODY = {"purpose": "CREATE", "target_email": "new.admin@example.test"}


@pytest.fixture
def wired(world: World) -> World:
    state = world.gated.app.state  # type: ignore[attr-defined]
    state.joined_commands = _runtime(world)
    state.approval_keyring = KEYS
    return world


def _post(world: World, path: str, token: str, body: dict[str, Any], key: str | None = None) -> Any:
    headers = {"idempotency-key": key} if key else {}
    return _gated(world, "POST", path, token, json=body, headers=headers)


def _rows(world: World, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    with world.root() as root:
        return root.execute(sql, args).fetchall()


def _issue(world: World, sid: str) -> tuple[str, uuid.UUID, str]:
    _enroll(world, sid)
    token = _token(world, sid)
    res = _post(world, "/admin/account-approvals", token, BODY, "idem-" + uuid.uuid4().hex[:12])
    assert res.status_code == 201, res.text
    approval = uuid.UUID(res.json()["approval_id"])
    [(code,)] = _rows(
        world,
        "SELECT context->>'code' FROM sbam.email_outbox WHERE kind='ACCOUNT_APPROVAL' AND idempotency_key=%s",
        f"account-approval:{approval}:code",
    )
    return token, approval, str(code)


def test_e2e01_intent_and_confirm_commit_digest_outbox_audit_and_one_operation(
    wired: World,
) -> None:
    token, approval, code = _issue(wired, "ap01")
    [(digest, state, attempts, mailbox)] = _rows(
        wired,
        "SELECT code_digest, state, attempts, approval_email FROM sbam.account_approvals WHERE id=%s",
        approval,
    )
    assert (
        len(digest) == 64
        and code not in digest
        and (state, attempts, mailbox) == ("PENDING", 0, "a@example.test")
    )
    assert len(code) == 6 and code.isdigit()
    audits = [
        a
        for (a,) in _rows(
            wired,
            "SELECT action FROM sbam.audit_log WHERE correlation_id LIKE %s OR entity_id=%s",
            "approval:%",
            str(approval),
        )
    ]
    assert "ACCOUNT_APPROVAL_REQUESTED" in audits
    assert not _rows(
        wired, "SELECT 1 FROM sbam.audit_log WHERE after::text LIKE %s", f"%{code}%"
    )  # the code is in no audit row
    done = _post(wired, f"/admin/account-approvals/{approval}/confirm", token, {"code": code})
    assert (
        done.status_code == 200
        and done.json()["state"] == "CONSUMED"
        and done.json()["operation_id"]
    )
    assert _rows(
        wired,
        "SELECT source_kind, state, idp_subject FROM sbam.identity_provisioning_operations WHERE source_id=%s",
        approval,
    ) == [("APPROVAL", "AWAITING_ACCEPTANCE", None)]
    replay = _post(wired, f"/admin/account-approvals/{approval}/confirm", token, {"code": code})
    assert replay.status_code == 200 and replay.json()["operation_id"] is None
    assert (
        len(
            _rows(
                wired,
                "SELECT 1 FROM sbam.identity_provisioning_operations WHERE source_id=%s",
                approval,
            )
        )
        == 1
    )


def test_e2e02_a_wrong_code_still_commits_its_charge_and_three_lock_the_intent(
    wired: World,
) -> None:
    token, approval, code = _issue(wired, "ap02")
    wrong = "000000" if code != "000000" else "111111"
    statuses = [
        _post(
            wired, f"/admin/account-approvals/{approval}/confirm", token, {"code": wrong}
        ).status_code
        for _ in range(3)
    ]
    assert statuses == [400, 400, 423]
    assert _rows(
        wired, "SELECT state, attempts FROM sbam.account_approvals WHERE id=%s", approval
    ) == [
        ("LOCKED", 3)
    ]  # the refusals COMMITTED
    assert (
        _post(
            wired, f"/admin/account-approvals/{approval}/confirm", token, {"code": code}
        ).status_code
        == 423
    )
    assert not _rows(
        wired, "SELECT 1 FROM sbam.identity_provisioning_operations WHERE source_id=%s", approval
    )


def test_e2e03_low_assurance_and_revoked_sessions_write_nothing(wired: World) -> None:
    _enroll(wired, "ap03")
    stale = wired.realm.token(
        ADMIN_A,
        tenant_id=[str(TENANT_A)],
        sid="ap03",
        auth_time=int(datetime.now(UTC).timestamp()),
        azp="sbam-admin",
        acr="1",
        email="a@example.test",
        email_verified=True,
        realm_access={"roles": ["sbam-admin"]},
    )
    before = _rows(wired, "SELECT count(*) FROM sbam.account_approvals")
    queued = _rows(wired, "SELECT count(*) FROM sbam.email_outbox WHERE kind='ACCOUNT_APPROVAL'")
    res = _post(wired, "/admin/account-approvals", stale, BODY, "idem-low-0001")
    assert (
        res.status_code == 401
        and "insufficient_user_authentication" in res.headers["www-authenticate"]
    )
    token = _token(wired, "ap03")
    assert _gated(wired, "POST", "/auth/logout-all", token).status_code == 204
    res = _post(wired, "/admin/account-approvals", token, BODY, "idem-rev-0001")
    assert (
        res.status_code == 401
    )  # the revoked session is refused by the authority, not just the token
    assert _rows(wired, "SELECT count(*) FROM sbam.account_approvals") == before
    assert (
        _rows(wired, "SELECT count(*) FROM sbam.email_outbox WHERE kind='ACCOUNT_APPROVAL'")
        == queued
    )


def test_e2e04_concurrent_confirms_through_the_real_adapter_create_one_operation(
    wired: World,
) -> None:
    import threading

    time.sleep(1.2)  # the previous test's logout-all advanced the authentication horizon
    token, approval, code = _issue(wired, "ap04")
    out: list[Any] = []

    def go() -> None:
        out.append(
            _post(wired, f"/admin/account-approvals/{approval}/confirm", token, {"code": code})
        )

    threads = [threading.Thread(target=go) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert sorted(r.status_code for r in out)[0] in (200, 409)
    assert (
        len(
            _rows(
                wired,
                "SELECT 1 FROM sbam.identity_provisioning_operations WHERE source_id=%s",
                approval,
            )
        )
        == 1
    )


def test_e2e05_another_tenants_acr2_admin_gets_the_single_concealed_404_through_the_real_path(
    wired: World,
) -> None:
    token, approval, code = _issue(wired, "ap05a")
    time.sleep(0.2)
    other_sid = "ap05b"
    other = wired.realm.token(
        ADMIN_B,
        tenant_id=[str(TENANT_B)],
        sid=other_sid,
        auth_time=int(datetime.now(UTC).timestamp()),
        azp="sbam-admin",
        acr="2",
        email="b@example.test",
        email_verified=True,
        realm_access={"roles": ["sbam-admin"]},
    )
    assert (
        _gated(wired, "GET", "/admin/projects", other).status_code == 200
    )  # tenant B's session is enrolled
    res = _post(wired, f"/admin/account-approvals/{approval}/confirm", other, {"code": code})
    assert res.status_code == 404 and res.json()["code"] == "NOT_FOUND"
    assert _rows(
        wired, "SELECT state, attempts FROM sbam.account_approvals WHERE id=%s", approval
    ) == [("PENDING", 0)]
    assert not _rows(
        wired, "SELECT 1 FROM sbam.identity_provisioning_operations WHERE source_id=%s", approval
    )
    done = _post(wired, f"/admin/account-approvals/{approval}/confirm", token, {"code": code})
    assert done.status_code == 200 and done.json()["state"] == "CONSUMED"  # the owner is unaffected
