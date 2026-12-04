"""DF-30: the API summary of a SOW version carries what its generation could not check (#1431)."""

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from sbam_api.sow.models import SowVersion
from sbam_api.sow.versions import summary
from sbam_contracts.sow_api import SowVerification


def row(verification: dict[str, Any] | None) -> SowVersion:
    return SowVersion(
        id=uuid.uuid4(),
        state="GENERATED",
        sow_id=uuid.uuid4(),
        version=1,
        source="GENERATED",
        run_id=uuid.uuid4(),
        knowledge_version_id=uuid.uuid4(),
        created_at=datetime.now(UTC),
        verification=verification,
    )


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        (None, None),  # checked in full, an FDE-saved version, or a generation before DF-30
        (
            {"unverified_modules": ["M-2"], "first_pass_used": False},
            SowVerification(unverified_modules=["M-2"]),
        ),
        (
            {"unverified_modules": [], "first_pass_used": True},
            SowVerification(first_pass_used=True),
        ),
    ],
)
def test_df30_the_summary_returns_the_stored_verification(
    stored: dict[str, Any] | None, expected: SowVerification | None
) -> None:
    out = summary(row(stored), {})
    assert out.verification == expected
    assert out.verification is None or out.verification.partial
