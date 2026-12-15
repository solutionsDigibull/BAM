"""Pre-SOW clarification (prototype): before the SOW is written, ask `sbam-sow` which facts the
SOW needs that the documents, masters and goal do not give, so the FDE can answer them first.

`ask_clarifications` reads the same OKF bundle and ranked context as the SOW (generate._bundle,
context.build_context) and answers `ClarificationQuestions`. The FDE's answers go to SOW generation
as the `answers` data block (generate_version(answers=...)); the grounding check counts them as a
source, so a figure the FDE gave is not refused as invented.

ponytail: single-pass context only (the SOW's `single` mode); staged / map_reduce reuse it later.
"""

import asyncio

from sbam_contracts.pipeline import StageRef
from sbam_contracts.runs import TaskQueue
from sbam_contracts.sow_clarify import ClarificationQuestions
from temporalio import activity

from sbam_workers.llm.embed import EmbedMeter, metered
from sbam_workers.llm.store import LlmScope
from sbam_workers.registry import activity_for
from sbam_workers.sow.context import build_context
from sbam_workers.sow.generate import ALIAS, SowDeps, _activity_scope, _bundle, _deps

PROMPT_ID = "sow-clarify"


def _check(answer: ClarificationQuestions) -> tuple[str, ...]:
    ids = [q.id for q in answer.questions]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    return tuple(f"questions: DUPLICATE_ID {i}" for i in dupes)


async def ask_clarifications(
    deps: SowDeps, inp: StageRef, scope: LlmScope
) -> ClarificationQuestions:
    """The questions for the FDE (possibly none) for the READY knowledge version `inp.ref_id`."""
    bundle = await asyncio.to_thread(_bundle, deps, inp)
    embed = deps.embed if deps.embed_for is None else deps.embed_for(inp.tenant_id, inp.project_id)
    context = await build_context(bundle, embed, budget_tokens=deps.budget_tokens)
    result = await deps.llm.run(
        ALIAS,
        PROMPT_ID,
        ClarificationQuestions,
        context.blocks,
        scope,
        validate=_check,
        manifest_extra=context.manifest,
    )
    return result.output


@activity_for(TaskQueue.LLM)
@activity.defn(name="clarify_sow")
async def clarify_sow(inp: StageRef) -> ClarificationQuestions:
    """The questions for the FDE about the READY knowledge version `inp.ref_id` (possibly none).
    Not started by any workflow yet: the API and the regenerate workflow wire it next."""
    scope = _activity_scope(inp)
    deps = _deps()
    with metered(EmbedMeter.of(deps.llm, scope)):
        return await ask_clarifications(deps, inp, scope)
