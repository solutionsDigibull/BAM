"""Privileged account approval; FDEs keep asynchronous invitations (ADR 0050).

Actor, session, approval mailbox and effective grants come from authenticated server state.
Clients cannot supply them. Activities receive only a durable operation ID, never an OTP.
"""

from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

from sbam_contracts._jsonschema import contract_schema
from sbam_contracts.identity import Email


class ApprovalState(StrEnum):
    PENDING = "PENDING"
    CONSUMED = "CONSUMED"
    LOCKED = "LOCKED"
    EXPIRED = "EXPIRED"


class ProvisioningState(StrEnum):
    AWAITING_ACCEPTANCE = "AWAITING_ACCEPTANCE"
    PENDING = "PENDING"
    PREPARED = "PREPARED"
    ACTIVE = "ACTIVE"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


class PrivilegedAccountIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    purpose: Literal["CREATE", "PROMOTE"]
    target_email: Email
    target_role: Literal["sbam-admin", "super-admin"]
    tenant_id: UUID | None = None
    target_user_id: UUID | None = None
    project_ids: tuple[UUID, ...] = Field(default=(), max_length=100)

    @model_validator(mode="after")
    def _scope(self) -> "PrivilegedAccountIntent":
        if (self.target_role == "super-admin") != (self.tenant_id is None):
            raise ValueError("super-admin has no tenant; sbam-admin requires a tenant")
        if (self.purpose == "PROMOTE") != (self.target_user_id is not None):
            raise ValueError("only promotion requires an existing target_user_id")
        if len(set(self.project_ids)) != len(self.project_ids):
            raise ValueError("project_ids must be unique")
        if self.target_role == "super-admin" and self.project_ids:
            raise ValueError("super-admin cannot hold tenant project assignments")
        return self


class AccountApprovalConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    intent_id: UUID
    code: SecretStr = Field(
        json_schema_extra={
            "pattern": "^[0-9]{6}$",
            "minLength": 6,
            "maxLength": 6,
            "writeOnly": True,
        }
    )

    @field_validator("code", mode="before")
    @classmethod
    def _six_digits(cls, value: Any) -> Any:
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if not isinstance(raw, str) or len(raw) != 6 or not raw.isascii() or not raw.isdigit():
            raise ValueError("code must contain exactly six ASCII digits")
        return value


class AccountApprovalPending(BaseModel):
    intent_id: UUID
    state: Literal["PENDING"] = "PENDING"
    expires_at: AwareDatetime


class AccountProvisioning(BaseModel):
    operation_id: UUID
    state: ProvisioningState


class ProvisionAccountInput(BaseModel):
    """Temporal history holds this ID only. The activity loads protected state from PostgreSQL."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    operation_id: UUID


def schemas() -> dict[str, dict[str, Any]]:
    models: dict[str, type[BaseModel]] = {
        "intent": PrivilegedAccountIntent,
        "confirm": AccountApprovalConfirm,
        "pending": AccountApprovalPending,
        "provisioning": AccountProvisioning,
        "activity_input": ProvisionAccountInput,
    }
    return {
        stem: contract_schema(model, f"account_approval/{stem}") for stem, model in models.items()
    }
