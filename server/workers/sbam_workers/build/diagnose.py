"""Why did a build fail: the code, the tests, or the spec itself? (agent mode)

A failed build used to end at "needs your review" whatever the cause, and Retry repeated the same
failure: the agent kept trying to satisfy a spec that cannot be satisfied (a success gate that hides
the escalation condition, a status the outputs do not allow) or to follow rules the spec never
states.

Before the agent's correction, this step asks `sbam-reviewer` to decide one cause from the spec and
the findings:

* CODE (the default): the agent corrects its package, as before. The diagnosis goes to it as one
  more finding, so it knows which part is wrong.
* TEST: the failing test expects what the spec does not say. The correction still runs on the code,
  and the finding tells the agent the test is suspect.
* SPEC: no code can fix it, or only the business can answer. The step turns the model's patch into a
  *held ISATVON patch*: the same record the classic corrector writes (`isatvon_corrected`, class
  BEHAVIOUR). The Sub-Skill waits in NEEDS_FDE_REVIEW and the FDE accepts or rejects the patch on
  the existing card (#499); accepting applies it and starts the next cycle. Nothing here edits the
  Sub-Skill.

A patch that does not apply, does not validate or does not compile is dropped, and the cause falls
back to CODE (the build must not stop on the model's bad patch). A model that cannot answer does not
stop the build either: the correction runs without a diagnosis.
"""

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Any, Final

from pydantic import BaseModel, ConfigDict, Field

from sbam_workers.build.codegen.correction import (
    PatchOp,
    apply_isatvon_patch,
    classify_patch,
    intake,
    recompile,
)
from sbam_workers.llm.client import (
    ContextTooLarge,
    LlmClient,
    LlmRequestRejected,
    LlmTransportError,
)
from sbam_workers.llm.reask import SchemaInvalidAfterRetries
from sbam_workers.llm.store import LlmScope

log = logging.getLogger(__name__)

ALIAS: Final = "sbam-reviewer"
PROMPT_ID: Final = "diagnose-failure"  # latest version: 1.1.0 reads `history`
MAX_PATCH_OPS: Final = 10
MAX_SPEC_CHARS: Final = 120_000


class Cause(StrEnum):
    CODE = "CODE"
    TEST = "TEST"
    SPEC = "SPEC"


class Diagnosis(BaseModel):
    """The model's answer (`diagnose-failure`)."""

    model_config = ConfigDict(extra="forbid", strict=True)

    cause: Cause
    rationale: Annotated[str, Field(min_length=1, max_length=2000)]
    question: Annotated[str, Field(max_length=600)] = ""
    isatvon_patch: list[PatchOp] | None = Field(default=None, max_length=MAX_PATCH_OPS)


@dataclass(frozen=True)
class SpecProposal:
    """A SPEC diagnosis whose patch applied, validated and compiled: ready to be held."""

    diagnosis: Diagnosis
    ops: list[PatchOp]
    sub_skill: dict[str, Any]  # the patched Sub-Skill
    loop_spec: bytes  # its recompiled loop_spec.json
    patch_class: Any
    changed_paths: tuple[str, ...]


@dataclass(frozen=True)
class Outcome:
    diagnosis: Diagnosis | None  # None: the model could not answer, or nothing to diagnose
    proposal: SpecProposal | None = None  # only for a SPEC diagnosis with a usable patch

    def finding(self) -> dict[str, Any] | None:
        """The diagnosis as one more finding for the agent's correction."""
        if self.diagnosis is None or self.diagnosis.cause is Cause.SPEC:
            return None  # a held SPEC question reaches the FDE, not the agent
        return {
            "gate": "DIAGNOSIS",
            "code": f"DIAGNOSIS_{self.diagnosis.cause.value}",
            "message": self.diagnosis.rationale,
            "severity": "HIGH",
        }


def request_context(
    sub_skill: Mapping[str, Any],
    findings: Sequence[Mapping[str, Any]],
    attempt: int,
    history: Sequence[Mapping[str, Any]] = (),
) -> dict[str, str]:
    """The `<data>` blocks of the request: the spec, the findings, the attempt count."""
    definition = json.dumps(sub_skill.get("isatvon_definition", {}), sort_keys=True)
    return {
        "sub_skill": definition[:MAX_SPEC_CHARS],
        "findings": json.dumps(intake(list(findings)), sort_keys=True),
        "attempt": str(attempt),
        "history": json.dumps(list(history), sort_keys=True),
    }


def proposal_of(
    diagnosis: Diagnosis, sub_skill: Mapping[str, Any], library_registry: Any
) -> SpecProposal | None:
    """The held patch for a SPEC diagnosis, or None when it has none or the patch is unusable."""
    if diagnosis.cause is not Cause.SPEC or not diagnosis.isatvon_patch:
        return None
    patched, rejected = apply_isatvon_patch(sub_skill, diagnosis.isatvon_patch, library_registry)
    if patched is None or rejected:
        log.info("diagnosis patch dropped: %s", [r.code.value for r in rejected])
        return None
    loop_spec, broken = recompile(patched)
    if loop_spec is None or broken:
        log.info("diagnosis patch dropped: it does not compile")
        return None
    kind, paths = classify_patch(diagnosis.isatvon_patch)
    return SpecProposal(diagnosis, list(diagnosis.isatvon_patch), patched, loop_spec, kind, paths)


class Diagnoser:
    """Asks the model; `LlmClient` checks the budget and logs the call."""

    def __init__(self, client: LlmClient) -> None:
        self.client = client

    async def run(
        self,
        scope: LlmScope,
        sub_skill: Mapping[str, Any],
        findings: Sequence[Mapping[str, Any]],
        attempt: int,
        library_registry: Any,
        history: Sequence[Mapping[str, Any]] = (),
    ) -> Outcome:
        if not findings:
            return Outcome(None)
        try:
            result = await self.client.run(
                ALIAS,
                PROMPT_ID,
                Diagnosis,
                request_context(sub_skill, findings, attempt, history),
                scope,
            )
        except (
            LlmTransportError,
            LlmRequestRejected,
            SchemaInvalidAfterRetries,
            ContextTooLarge,
        ) as exc:
            # The model could not answer: the correction goes on without a diagnosis. Anything else
            # (a spent budget, a programming error) is not hidden here: it ends the stage.
            log.warning("diagnosis unavailable (%s)", type(exc).__name__)
            return Outcome(None)
        diagnosis: Diagnosis = result.output
        return Outcome(diagnosis, proposal_of(diagnosis, sub_skill, library_registry))
