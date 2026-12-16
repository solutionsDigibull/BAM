"""Internal relay-to-API advisory snapshot. No SMTP configuration values or credentials."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, StrictBool


class MailConfigurationSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    host_set: StrictBool
    from_set: StrictBool
    configured: StrictBool
    observed_at: AwareDatetime
