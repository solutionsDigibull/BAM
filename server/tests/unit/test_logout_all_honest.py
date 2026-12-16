"""`POST /auth/logout-all` must never answer 204 ("signed out everywhere") when nothing was revoked.

Operators have no logout-everywhere authority yet, and a tenant-less account with no account
authority configured has nothing to revoke through. Both refuse instead of lying. The tenant and
account paths that DO revoke are covered in the Postgres authority tests.
"""

import uuid
from typing import Any

import pytest
from sbam_api.core.auth import ROLE_SUPER_ADMIN, CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.identity.repositories import central_authority as authority
from sbam_api.identity.session_gate import CentralSessionGate


def _gate(**kw: Any) -> CentralSessionGate:
    def never() -> Any:
        raise AssertionError("no database may be touched on a refused logout-all")

    return CentralSessionGate(never, "issuer", **kw)


def _user(*roles: str, tenant: uuid.UUID | None = None) -> CurrentUser:
    return CurrentUser(
        user_id=uuid.uuid4(),
        keycloak_sub="sub",
        tenant_id=tenant,
        roles=frozenset(roles),
        session_id="sid-1",
        auth_time=1,
    )


def test_logout_all_t01_operator_is_refused_not_told_signed_out_everywhere() -> None:
    with pytest.raises(ApiError) as exc:
        _gate().revoke_all(_user(ROLE_SUPER_ADMIN))
    assert exc.value.status == 501
    assert "NOT revoked" in str(exc.value.detail)


def test_logout_all_t02_account_without_authority_is_refused() -> None:
    with pytest.raises(ApiError) as exc:
        _gate(account_sessions=None).revoke_all(_user("fde"))
    assert exc.value.status == 503


def test_logout_all_t03_an_account_with_authority_still_revokes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, str]] = []

    def fake(session: Any, *, issuer: str, subject: str, sid: str) -> int:
        calls.append((issuer, subject, sid))
        return 7

    class _Session:
        def __enter__(self) -> "_Session":
            return self

        def __exit__(self, *_: object) -> None: ...

        def commit(self) -> None: ...

    monkeypatch.setattr(authority, "account_revoke_all", fake)
    gate = _gate(account_sessions=lambda: lambda: _Session())
    assert gate.revoke_all(_user("fde")) == 7
    assert calls == [("issuer", "sub", "sid-1")]
