"""Pre-SOW clarification (prototype in the eval harness): the questions SBAM asks the FDE before it
writes the SOW, and the FDE's answers. Contract first: this module is the shape both the
`sow-clarify` prompt answers and the SOW generation reads (`answers` data block)."""

from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from sbam_contracts.sow import SECTIONS

MAX_QUESTIONS: Final = 12
Section = Literal[SECTIONS]  # type: ignore[valid-type]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class ClarifyQuestion(_Strict):
    id: Annotated[str, Field(pattern=r"^Q\d{1,2}$")]  # Q1, Q2, ... in the order asked
    question: Annotated[str, Field(min_length=10, max_length=400)]
    why: Annotated[str, Field(min_length=5, max_length=400)]  # what the SOW cannot state without it
    section: Section  # the SOW section that needs the answer
    blocking: bool  # True: a feature or a criterion cannot be specified without it


class ClarificationQuestions(_Strict):
    """`sbam-sow` / `sow-clarify`'s answer. No questions is a valid answer (nothing is missing)."""

    questions: Annotated[list[ClarifyQuestion], Field(max_length=MAX_QUESTIONS)]


class ClarifyAnswer(_Strict):
    id: str  # the question's id
    question: str
    answer: str  # the FDE's own words; "Not decided yet" keeps it an open point


def answers_block(answers: list[ClarifyAnswer]) -> str:
    """The `answers` data block of SOW generation: one Q/A pair per line pair."""
    return "\n".join(f"{a.id}: {a.question}\nFDE: {a.answer}" for a in answers)
