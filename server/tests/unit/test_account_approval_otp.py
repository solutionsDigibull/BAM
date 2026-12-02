"""#1338: privileged approval is bound to the complete operation and authenticated session."""

import hmac
import secrets
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sbam_api.identity import approval_otp as otp
from sbam_contracts.account_approval import ApprovalState, PrivilegedAccountIntent

NOW = datetime(2026, 12, 2, tzinfo=UTC)
KEY = bytes(range(32))


def operation(**changes: Any) -> PrivilegedAccountIntent:
    return PrivilegedAccountIntent.model_validate(
        {
            "purpose": "CREATE",
            "target_email": "NEW@example.test",
            "target_role": "sbam-admin",
            "tenant_id": uuid4(),
            **changes,
        }
    )


def issued(**changes: Any) -> otp.IssuedApproval:
    return otp.issue(
        **{
            "key": KEY,
            "intent_id": uuid4(),
            "actor_sub": "operator",
            "actor_session_id": "login-session",
            "operation": operation(),
            "now": NOW,
            "approval_email": "operator@example.test",
            **changes,
        }
    )


def verify(challenge: otp.IssuedApproval, **changes: Any) -> otp.ApprovalDecision | None:
    return otp.verify(
        KEY,
        challenge.binding,
        challenge.digest,
        changes.pop("current", otp.ApprovalDecision()),
        **{
            "actor_sub": "operator",
            "actor_session_id": "login-session",
            "approval_email": "operator@example.test",
            "code": challenge.code,
            "now": NOW,
            **changes,
        },
    )


@pytest.mark.parametrize("draw,expected", [(0, "000000"), (7, "000007"), (999999, "999999")])
def test_id_t02_secure_draw_preserves_full_six_digit_range(
    monkeypatch: pytest.MonkeyPatch, draw: int, expected: str
) -> None:
    def randbelow(limit: int) -> int:
        assert limit == 1_000_000
        return draw

    monkeypatch.setattr(secrets, "randbelow", randbelow)
    challenge = issued()
    assert challenge.code.get_secret_value() == expected
    assert challenge.binding.expires_at == NOW + timedelta(minutes=5)
    assert "code=" not in repr(challenge) and "digest=" not in repr(challenge)


@pytest.mark.parametrize("field", ["intent_id", "actor_sub", "actor_session_id", "expires_at"])
def test_id_t03_changing_binding_fields_invalidates_approval(field: str) -> None:
    challenge = issued()
    changed: Any = {
        "intent_id": uuid4(),
        "actor_sub": "other",
        "actor_session_id": "other-session",
        "expires_at": challenge.binding.expires_at + timedelta(microseconds=1),
    }[field]
    binding = replace(challenge.binding, **{field: changed})
    result = otp.verify(
        KEY,
        binding,
        challenge.digest,
        otp.ApprovalDecision(),
        actor_sub=binding.actor_sub,
        actor_session_id=binding.actor_session_id,
        approval_email="operator@example.test",
        code=challenge.code,
        now=NOW,
    )
    assert result is not None and not result.accepted and result.attempts == 1


@pytest.mark.parametrize(
    "field", ["purpose", "tenant_id", "target_email", "target_role", "project_ids"]
)
def test_id_t03_changing_operation_invalidates_approval(field: str) -> None:
    challenge = issued()
    alternatives: dict[str, dict[str, Any]] = {
        "purpose": {"purpose": "PROMOTE", "target_user_id": uuid4()},
        "tenant_id": {"tenant_id": uuid4()},
        "target_email": {"target_email": "another@example.test"},
        "target_role": {"target_role": "super-admin", "tenant_id": None},
        "project_ids": {"project_ids": [uuid4()]},
    }
    changes = alternatives[field]
    altered = PrivilegedAccountIntent.model_validate(
        challenge.binding.operation.model_dump() | changes
    )
    result = verify(replace(challenge, binding=replace(challenge.binding, operation=altered)))
    assert result is not None and not result.accepted


def test_id_t03_changing_promotion_subject_invalidates_approval() -> None:
    challenge = issued(operation=operation(purpose="PROMOTE", target_user_id=uuid4()))
    altered = challenge.binding.operation.model_copy(update={"target_user_id": uuid4()})
    result = verify(replace(challenge, binding=replace(challenge.binding, operation=altered)))
    assert result is not None and not result.accepted


def test_id_t04_correct_code_consumes_once_and_cannot_replay() -> None:
    challenge = issued()
    result = verify(challenge)
    assert result == otp.ApprovalDecision(ApprovalState.CONSUMED, 0, accepted=True)
    assert verify(challenge, current=result) == otp.ApprovalDecision(ApprovalState.CONSUMED, 0)


@pytest.mark.parametrize(
    "field,value", [("actor_sub", "stranger"), ("actor_session_id", "new-login")]
)
def test_id_t04_wrong_actor_or_session_cannot_inspect_or_spend_attempts(
    field: str, value: str
) -> None:
    assert verify(issued(), **{field: value}) is None


@pytest.mark.parametrize("seconds", [300, 301])
def test_id_t04_exact_expiry_is_rejected(seconds: int) -> None:
    assert verify(issued(), now=NOW + timedelta(seconds=seconds)) == otp.ApprovalDecision(
        ApprovalState.EXPIRED
    )


def test_id_t04_third_failure_locks_only_the_intent() -> None:
    challenge = issued()
    # Guaranteed different, without a probabilistic OTP-collision assertion.
    wrong = SecretStr(f"{(int(challenge.code.get_secret_value()) + 1) % 1_000_000:06d}")
    decision = otp.ApprovalDecision()
    for attempt in range(1, 4):
        result = verify(challenge, code=wrong, current=decision)
        assert result is not None and not result.accepted and result.attempts == attempt
        decision = result
    assert decision.state == ApprovalState.LOCKED
    assert verify(challenge, current=decision) == decision
    fresh = verify(issued())
    assert fresh is not None and fresh.accepted


@pytest.mark.parametrize(
    "code", ["12345", "\uff11\uff12\uff13\uff14\uff15\uff16", "1234567", "\n123456"]
)
def test_id_t04_malformed_code_is_a_failed_attempt(code: str) -> None:
    result = verify(issued(), code=SecretStr(code))
    assert result is not None and not result.accepted and result.attempts == 1


def test_id_t04_comparison_uses_constant_time_primitive(monkeypatch: pytest.MonkeyPatch) -> None:
    challenge = issued()
    compare = hmac.compare_digest
    calls = []

    def tracked(left: bytes, right: bytes) -> bool:
        calls.append((len(left), len(right)))
        return compare(left, right)

    monkeypatch.setattr(hmac, "compare_digest", tracked)
    result = verify(challenge)
    assert result is not None and result.accepted
    assert calls == [(32, 32)]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"key": b"short"}, "32 bytes"),
        ({"now": NOW.replace(tzinfo=None)}, "time zone"),
        ({"actor_session_id": ""}, "authenticated actor"),
    ],
)
def test_id_t04_keys_and_timestamps_fail_closed(changes: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        issued(**changes)
    with pytest.raises(ValueError, match="negative"):
        otp.ApprovalDecision(attempts=-1)
    with pytest.raises(ValueError, match="only consumed"):
        otp.ApprovalDecision(accepted=True)


def test_id_t03_changed_verified_approval_mailbox_cannot_confirm() -> None:
    challenge = issued()
    assert verify(challenge, approval_email="changed@example.test") is None
    changed = replace(challenge.binding, approval_email="changed@example.test")
    result = verify(replace(challenge, binding=changed), approval_email="changed@example.test")
    assert result is not None and not result.accepted
