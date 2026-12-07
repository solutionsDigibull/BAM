"""DF-30: a SOW version says how much of its generation was checked (#1431).

The contract only: the backend fills it in the next step, the UI shows the warning after that.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError
from sbam_contracts.sow_api import SowVerification, SowVersionDetail, SowVersionSummary


def summary(**extra: Any) -> SowVersionSummary:
    return SowVersionSummary.model_validate(
        {
            "id": uuid.uuid4(),
            "version": 1,
            "status": "IN_REVIEW",
            "source": "GENERATED",
            "knowledge_version_id": uuid.uuid4(),
            "created_at": datetime.now(UTC),
            **extra,
        }
    )


def test_df30_an_older_or_fde_saved_version_has_no_verification() -> None:
    assert summary().verification is None
    assert SowVersionDetail.model_validate(summary().model_dump()).verification is None


@pytest.mark.parametrize(
    ("verification", "partial"),
    [
        ({}, False),  # every module's features were checked
        ({"unverified_modules": ["M-2", "M-5"]}, True),  # two modules kept their drafts
        ({"first_pass_used": True}, True),  # the merged document failed: the first pass is shown
    ],
)
def test_df30_partial_when_a_module_kept_its_draft_or_the_first_pass_was_used(
    verification: dict[str, Any], partial: bool
) -> None:
    found = summary(verification=verification).verification
    assert found is not None and found.partial is partial


def test_df30_the_verification_round_trips_through_json() -> None:
    original = summary(verification={"unverified_modules": ["M-3"], "first_pass_used": False})
    again = SowVersionSummary.model_validate_json(original.model_dump_json())
    assert again.verification == SowVerification(unverified_modules=["M-3"])


def test_df30_the_verification_is_strict() -> None:
    with pytest.raises(ValidationError):
        SowVerification.model_validate({"unverified_modules": ["M-1"], "surprise": True})
    with pytest.raises(ValidationError):
        SowVerification.model_validate({"unverified_modules": ["M" * 65]})
