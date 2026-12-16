"""Test helper: the recovery permit arguments the job routines take (generation, deployment,
permit_until). Isolated-environment stand-in for the externally leased fence (same values as
`IsolatedRecoveryFence`).
"""

from datetime import UTC, datetime, timedelta

GENERATION, DEPLOYMENT = 1, "local"


def permit(seconds: int = 25) -> tuple[int, str, datetime]:
    return GENERATION, DEPLOYMENT, datetime.now(UTC) + timedelta(seconds=seconds)
