"""The request-path adapter for a NO-TENANT account (migration 0107): fail-closed, no database
needed."""

import uuid
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import HTTPException
from sbam_api.core.auth import CurrentUser
from sbam_api.core.conventions import ApiError
from sbam_api.identity import session_gate
from sbam_api.identity.repositories.central_authority import Admission
from sbam_api.identity.session_gate import CentralSessionGate
from sqlalchemy.orm import Session, sessionmaker

ISSUER = "https://kc.example/realms/bullm"


def _user(**kw: Any) -> CurrentUser:
    base: dict[str, Any] = dict(
        user_id=uuid.uuid4(), keycloak_sub="sub-1", tenant_id=None, roles=frozenset({"sbam-fde"}),
        session_id="sid-1", auth_time=int(datetime.now(UTC).timestamp()) - 5,
    )  # fmt: skip
    return CurrentUser(**{**base, **kw})


def _request(method: str = "GET") -> Any:
    return SimpleNamespace(method=method, url=SimpleNamespace(path="/api/v1/me"), headers={})


def _factory(box: dict[str, Any]) -> Any:
    class _Session:
        def commit(self) -> None:
            box["committed"] = True

    @contextmanager
    def scope() -> Any:
        yield _Session()

    return lambda: lambda: scope()


def test_no_account_authority_means_a_no_tenant_account_is_refused() -> None:
    gate = CentralSessionGate(cast(Callable[[], sessionmaker[Session]], lambda: None), ISSUER)
    with pytest.raises((ApiError, HTTPException)):
        gate.admit(_user(), _request())


def test_an_allow_returns_the_state_and_a_deny_is_a_401(monkeypatch: pytest.MonkeyPatch) -> None:
    box: dict[str, Any] = {}
    now = datetime.now(UTC)
    outcomes = iter(
        [
            Admission("ALLOW", None, now + timedelta(hours=1), now + timedelta(minutes=5)),
            Admission("DENY", "admission_revoked", None, None),
        ]
    )
    monkeypatch.setattr(session_gate.authority, "account_admit", lambda *a, **k: next(outcomes))
    gate = CentralSessionGate(
        cast(Callable[[], sessionmaker[Session]], lambda: None),
        ISSUER,
        None,
        cast(Callable[[], sessionmaker[Session]], _factory(box)),
    )
    state = gate.admit(_user(), _request())
    assert state.expires_at > now and box["committed"]
    with pytest.raises((ApiError, HTTPException)) as refused:
        gate.admit(_user(), _request())
    assert getattr(refused.value, "status", getattr(refused.value, "status_code", None)) == 401


def test_an_unreachable_authority_is_a_401_not_an_admission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(*a: Any, **k: Any) -> Admission:
        raise RuntimeError("database down")

    monkeypatch.setattr(session_gate.authority, "account_admit", boom)
    gate = CentralSessionGate(
        cast(Callable[[], sessionmaker[Session]], lambda: None),
        ISSUER,
        None,
        cast(Callable[[], sessionmaker[Session]], _factory({})),
    )
    with pytest.raises((ApiError, HTTPException)):
        gate.admit(_user(), _request())


def test_a_token_without_a_session_id_or_auth_time_is_refused() -> None:
    gate = CentralSessionGate(
        cast(Callable[[], sessionmaker[Session]], lambda: None),
        ISSUER,
        None,
        cast(Callable[[], sessionmaker[Session]], _factory({})),
    )
    for user in (_user(session_id=None), _user(auth_time=None)):
        with pytest.raises((ApiError, HTTPException)):
            gate.admit(user, _request())
