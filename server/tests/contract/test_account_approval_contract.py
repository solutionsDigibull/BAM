"""#1338 ID-T01: the account operation is strict, secret-masked and tenant-consistent."""

import json
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sbam_contracts.account_approval import (
    AccountApprovalConfirm,
    AccountApprovalPending,
    AccountProvisioning,
    PrivilegedAccountIntent,
    ProvisionAccountInput,
)


def valid(**changes: Any) -> dict[str, Any]:
    return {
        "purpose": "CREATE",
        "target_email": "Person@EXAMPLE.test",
        "target_role": "sbam-admin",
        "tenant_id": str(uuid4()),
        **changes,
    }


def test_id_t01_intent_normalizes_mail_and_cannot_be_mutated() -> None:
    value = PrivilegedAccountIntent.model_validate(valid())
    assert value.target_email == "person@example.test"
    with pytest.raises(ValidationError):
        value.target_email = "other@example.test"


@pytest.mark.parametrize(
    "changes",
    [
        {"actor_sub": "spoofed"},
        {"actor_session_id": "spoofed"},
        {"approval_recipient": "other@example.test"},
        {"target_role": "sbam-fde"},
        {"tenant_id": None},
        {"target_role": "super-admin"},
        {"purpose": "PROMOTE"},
        {"target_user_id": str(uuid4())},
    ],
)
def test_id_t01_untrusted_or_inconsistent_intent_is_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        PrivilegedAccountIntent.model_validate(valid(**changes))


def test_id_t01_super_admin_and_promotion_shapes_are_explicit() -> None:
    assert PrivilegedAccountIntent.model_validate(valid(target_role="super-admin", tenant_id=None))
    assert PrivilegedAccountIntent.model_validate(valid(purpose="PROMOTE", target_user_id=uuid4()))
    project = uuid4()
    with pytest.raises(ValidationError, match="unique"):
        PrivilegedAccountIntent.model_validate(valid(project_ids=[project, project]))
    with pytest.raises(ValidationError, match="cannot hold"):
        PrivilegedAccountIntent.model_validate(
            valid(target_role="super-admin", tenant_id=None, project_ids=[project])
        )


@pytest.mark.parametrize(
    "code",
    [123456, "12345", "1234567", "\uff11\uff12\uff13\uff14\uff15\uff16", " 123456", "123456\n"],
)
def test_id_t01_confirm_accepts_only_six_ascii_digits(code: Any) -> None:
    with pytest.raises(ValidationError):
        AccountApprovalConfirm(intent_id=uuid4(), code=code)


def test_id_t01_code_is_masked_and_write_only() -> None:
    request = AccountApprovalConfirm.model_validate({"intent_id": str(uuid4()), "code": "000123"})
    assert request.code.get_secret_value() == "000123"
    assert "000123" not in repr(request)
    assert "000123" not in request.model_dump_json()
    schema = AccountApprovalConfirm.model_json_schema()["properties"]["code"]
    assert schema["writeOnly"] and schema["pattern"] == "^[0-9]{6}$"
    assert schema["minLength"] == schema["maxLength"] == 6


@pytest.mark.parametrize(
    "model", [AccountApprovalPending, AccountProvisioning, ProvisionAccountInput]
)
def test_id_t01_responses_and_activity_input_have_no_otp_or_key(model: Any) -> None:
    schema = model.model_json_schema()
    assert not set(schema["properties"]) & {"code", "digest", "key", "actor_session_id"}
    assert "SecretStr" not in json.dumps(schema)


def test_id_t01_temporal_input_is_only_a_durable_job_id() -> None:
    assert set(ProvisionAccountInput.model_fields) == {"operation_id"}
    with pytest.raises(ValidationError):
        ProvisionAccountInput.model_validate({"operation_id": str(uuid4()), "code": "000123"})


def test_id_t01_invalid_code_is_not_echoed_by_validation_error_formatting() -> None:
    invalid = "000123x"
    with pytest.raises(ValidationError) as error:
        AccountApprovalConfirm.model_validate({"intent_id": str(uuid4()), "code": invalid})
    assert invalid not in str(error.value)
    # Structured error consumers must omit input, as the API's problem+json handler does.
    assert invalid not in json.dumps(error.value.errors(include_input=False, include_context=False))
