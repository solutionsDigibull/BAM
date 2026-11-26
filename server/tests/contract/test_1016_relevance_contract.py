"""#1016 (B2) contract tests: `DocumentRelevance` gains method / embed_model / evidence (ADR 0046).

Rows stored before #1016 must still validate, and an LLM score must dump exactly as before.
"""

from typing import Any

import pytest
from pydantic import ValidationError
from sbam_contracts.documents import (
    RELEVANCE_SNIPPET_MAX,
    DocumentRelevance,
    RelevanceAnswer,
    RelevanceEvidence,
)

SHA = "a" * 64
OLD_ROW: dict[str, Any] = {  # a row as #802 stores it
    "level": "HIGH",
    "score": 88,
    "reason": "Lists the parts the agent must price.",
    "goal_sha256": SHA,
    "scored_at": "2026-11-20T10:00:00Z",
}
EVIDENCE = {
    "location": "sheet PCP, cell D3",
    "snippet": "Control plan: crimp height",
    "similarity": 0.514,
}
EMBEDDING_ROW: dict[str, Any] = {
    "level": "HIGH",
    "score": 73,
    "reason": "Best match in sheet PCP, cell D3 (similarity 0.51): Control plan: crimp height",
    "goal_sha256": SHA,
    "scored_at": "2026-11-25T10:00:00Z",
    "method": "embedding",
    "embed_model": "text-embedding-3-small",
    "evidence": [EVIDENCE, {**EVIDENCE, "similarity": 0.48}, {**EVIDENCE, "similarity": 0.47}],
}


def test_1016_b2_a_row_stored_before_1016_still_validates_as_llm() -> None:
    row = DocumentRelevance.model_validate(OLD_ROW)
    assert (row.method, row.embed_model, row.evidence) == ("llm", None, [])


def test_1016_b2_an_llm_score_dumps_exactly_as_before() -> None:
    """What `ingest/relevance.py` stores (`exclude_defaults=True`): the five #802 keys only."""
    row = DocumentRelevance.model_validate(OLD_ROW)
    assert row.model_dump(mode="json", exclude_defaults=True) == OLD_ROW


def test_1016_b2_an_embedding_row_round_trips() -> None:
    row = DocumentRelevance.model_validate(EMBEDDING_ROW)
    dumped = row.model_dump(mode="json", exclude_defaults=True)
    assert dumped == EMBEDDING_ROW
    assert DocumentRelevance.model_validate(dumped) == row


@pytest.mark.parametrize(
    "change",
    [
        {"extra": 1},
        {"method": "vector"},
        {"embed_model": ""},
        {"evidence": [{**EVIDENCE, "page": 3}]},
        {"evidence": [{**EVIDENCE, "snippet": "x" * (RELEVANCE_SNIPPET_MAX + 1)}]},
        {"evidence": [{**EVIDENCE, "similarity": 1.01}]},
        {"evidence": [{**EVIDENCE, "similarity": -0.1}]},
        {"evidence": [{**EVIDENCE, "location": " "}]},
    ],
    ids=[
        "extra-field",
        "unknown-method",
        "empty-model",
        "evidence-extra-field",
        "long-snippet",
        "similarity-above-1",
        "negative-similarity",
        "blank-location",
    ],
)
def test_1016_b2_invalid_rows_are_refused(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        DocumentRelevance.model_validate({**EMBEDDING_ROW, **change})


def test_1016_b2_an_embedding_score_still_fits_its_level_band() -> None:
    with pytest.raises(ValidationError, match=r"scores 67\.\.100"):
        DocumentRelevance.model_validate({**EMBEDDING_ROW, "score": 60})


def test_1016_b2_the_model_answer_is_unchanged() -> None:
    """The LLM's output schema (`score-relevance`) gains nothing: an added `method` is re-asked."""
    assert set(RelevanceAnswer.model_fields) == {"level", "score", "reason"}
    with pytest.raises(ValidationError):
        RelevanceAnswer.model_validate(
            {"level": "HIGH", "score": 88, "reason": "Lists parts.", "method": "llm"}
        )


def test_1016_b2_evidence_is_strict() -> None:
    assert RelevanceEvidence.model_validate(EVIDENCE).similarity == 0.514
    assert RelevanceEvidence.model_validate({**EVIDENCE, "snippet": ""}).snippet == ""
