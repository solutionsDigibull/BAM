"""#884: the DocumentDigest contract (map step of per-document SOW generation)."""

import json
import uuid

import pytest
from pydantic import ValidationError
from sbam_contracts.sow import DocumentDigest

DOC = str(uuid.uuid4())


def digest(**over: object) -> str:
    body = {
        "document_version_id": DOC,
        "points": [{"text": "R-03: code must exist", "okf_ref_ids": ["c1"]}],
    }
    return json.dumps(body | over)


def test_884_a_digest_parses_from_json() -> None:
    parsed = DocumentDigest.model_validate_json(digest())
    assert str(parsed.document_version_id) == DOC and parsed.points[0].okf_ref_ids == ["c1"]


@pytest.mark.parametrize(
    "bad",
    [
        {"points": []},  # a digest with nothing in it
        {"points": [{"text": "x", "okf_ref_ids": []}]},  # a fact nothing states cannot be cited
        {"points": [{"text": "x", "okf_ref_ids": ["c1"], "extra": 1}]},  # unknown field
        {"document_version_id": "not-a-uuid"},
    ],
)
def test_884_b_a_malformed_digest_is_refused(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        DocumentDigest.model_validate_json(digest(**bad))
