"""Response model of the session state endpoints (M6)."""

from datetime import datetime

from pydantic import BaseModel


class SessionInfo(BaseModel):
    enforced: bool
    expires_at: datetime | None  # absolute/idle horizon, server clock (UTC)
    idle_expires_at: datetime | None
    step_up_fresh: bool
