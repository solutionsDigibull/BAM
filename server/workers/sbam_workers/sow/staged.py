"""Staged SOW generation (#1300 follow-up, `SOW_GENERATION_MODE=staged`).

A one-shot answer over a large bundle keeps every feature short (a 60k-token context answered in
under 2k tokens, one module, one feature). Staged writes the SOW in two passes:

  PASS 1   `sow-generate` over the ranked bundle, as `single` does: the whole SowDocument. It fixes
           the frame: overview, roles, scope, integrations, rules, acceptance.
  OUTLINE  `sow-outline` decides the modules again, each naming the in-scope items it covers; an
           in-scope item no module covers is re-asked (UNCOVERED_SCOPE). If it keeps failing, the
           plan's modules stay.
  PASS 2   one `sow-module-features` call per module, over the passages ranked for that module, with
           the first pass's SOW (without its features) as the frame: that module's features written
           in full (`ModuleFeatures`). They replace the module's draft features. A module whose
           answer still fails its checks after the re-asks keeps its draft features (logged), so
           one bad module never costs the SOW.

Citation integrity (ADR 0001): each answer's citations are checked against the context of the call
that wrote them, then mapped to their OKF ids; the merged document is checked again against the
whole bundle. When that final check fails, the first pass's answer is returned as it is.
"""

import dataclasses
import json
import logging
from collections.abc import Callable, Sequence
from typing import Any, Final

from sbam_contracts.sow import AnyCitation, ModuleFeatures, SowDocument, SowOutline
from sbam_contracts.sow_api import SowVerification

from sbam_workers.llm.client import LlmClient, LlmResult
from sbam_workers.llm.reask import CODE_HINTS, SchemaInvalidAfterRetries
from sbam_workers.llm.store import LlmScope
from sbam_workers.sow.context import Bundle, Embed, SowContext, build_context
from sbam_workers.sow.grounding import feature_number_fields, number_errors, source_text

log = logging.getLogger("sbam_workers.sow.staged")

ALIAS: Final = "sbam-sow"
PROMPT_ID: Final = "sow-generate"
FEATURES_PROMPT_ID: Final = "sow-module-features"
OUTLINE_PROMPT_ID: Final = "sow-outline"
# A module's passages get half the SOW's token budget: it is one module's share of the documents,
# and the frame and the masters go with it.
MODULE_BUDGET_DIVISOR: Final = 2

CitationErrors = Callable[[SowContext, Sequence[tuple[str, AnyCitation]]], tuple[str, ...]]
DocumentCheck = Callable[[SowContext], Callable[[SowDocument], tuple[str, ...]]]


def real_ids(node: Any, context: SowContext) -> Any:
    """A copy of `node` (JSON data) with every citation's short id (`c12`) mapped to its OKF id."""
    if isinstance(node, dict):
        out = {k: real_ids(v, context) for k, v in node.items()}
        if isinstance(out.get("okf_ref_id"), str):
            out["okf_ref_id"] = context.resolve(out["okf_ref_id"])
        return out
    if isinstance(node, list):
        return [real_ids(v, context) for v in node]
    return node


def check_features(
    context: SowContext, module_id: str, citation_errors: CitationErrors, frame: str = ""
) -> Callable[[ModuleFeatures], tuple[str, ...]]:
    """Every feature belongs to the module asked for, cites what this call was sent, and states no
    number that is neither in that text nor in the (already checked) SOW frame."""
    source = source_text(context.blocks, [frame])

    def check(answer: ModuleFeatures) -> tuple[str, ...]:
        errors = [
            f"features.{i}.module_id: MODULE_MISMATCH"
            for i, f in enumerate(answer.features)
            if f.module_id != module_id
        ]
        cited = [
            (f"features.{i}.citations", c)
            for i, f in enumerate(answer.features)
            for c in f.citations
        ]
        numbers = number_errors(feature_number_fields(answer.features), source)
        return tuple(dict.fromkeys([*errors, *citation_errors(context, cited), *numbers]))

    return check


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=1)


def check_outline(
    context: SowContext, in_scope: int, citation_errors: CitationErrors, frame: str
) -> Callable[[SowOutline], tuple[str, ...]]:
    """Every in-scope item is covered by a module, `covers` names only items that exist, module ids
    are unique, citations are what this call was sent, and no purpose states an invented number."""
    source = source_text(context.blocks, [frame])

    def check(answer: SowOutline) -> tuple[str, ...]:
        errors: list[str] = []
        unknown = CODE_HINTS["UNKNOWN_SCOPE_ITEM"]
        seen: set[str] = set()
        covered: set[int] = set()
        for i, m in enumerate(answer.modules):
            if m.id in seen:
                errors.append(f"modules.{i}.id: DUPLICATE_ID {m.id}")
            seen.add(m.id)
            for j, n in enumerate(m.covers):
                if not 1 <= n <= in_scope:
                    errors.append(f"modules.{i}.covers.{j}: UNKNOWN_SCOPE_ITEM ({unknown})")
                covered.add(n)
        why = CODE_HINTS["UNCOVERED_SCOPE"]
        errors += [
            f"in_scope.{n}: UNCOVERED_SCOPE ({why})"
            for n in range(1, in_scope + 1)
            if n not in covered
        ]
        cited = [
            (f"modules.{i}.citations", c) for i, m in enumerate(answer.modules) for c in m.citations
        ]
        purposes = [(f"modules.{i}.purpose", m.purpose) for i, m in enumerate(answer.modules)]
        return tuple(
            dict.fromkeys(
                [*errors, *citation_errors(context, cited), *number_errors(purposes, source)]
            )
        )

    return check


def _with_answers(context: SowContext, answers: str | None) -> SowContext:
    """The FDE's replies as the `answers` data block (and so a grounding source, grounding.py)."""
    if answers:
        context.blocks["answers"] = answers
    return context


async def _outline(
    llm: LlmClient,
    bundle: Bundle,
    embed: Embed,
    scope: LlmScope,
    draft: dict[str, Any],
    *,
    budget_tokens: int,
    citation_errors: CitationErrors,
    hint: str | None,
    fresh: bool,
    answers: str | None,
) -> tuple[LlmResult[SowOutline], SowContext] | None:
    """The outline answer and its context; None (the plan's modules stay) when it keeps failing."""
    in_scope: list[str] = draft["scope"]["in_scope"]
    frame = _json({k: v for k, v in draft.items() if k != "features"})
    context = _with_answers(
        await build_context(
            bundle, embed, budget_tokens=max(budget_tokens // MODULE_BUDGET_DIVISOR, 1), hint=hint
        ),
        answers,
    )
    kept = ("chunks", "entities", "masters", "goal", "hint", "answers")
    blocks = {k: context.blocks[k] for k in kept if context.blocks.get(k)} | {
        "sow": frame,
        "in_scope": "\n".join(f"{n}. {item}" for n, item in enumerate(in_scope, 1)),
    }
    try:
        answer = await llm.run(
            ALIAS,
            OUTLINE_PROMPT_ID,
            SowOutline,
            blocks,
            dataclasses.replace(scope, activity_id=f"{scope.activity_id}:outline"),
            validate=check_outline(context, len(in_scope), citation_errors, frame),
            manifest_extra={**context.manifest, "stage": "OUTLINE"},
            fresh=fresh,
        )
    except SchemaInvalidAfterRetries as exc:
        log.warning("staged SOW: the plan's modules kept", extra={"answers": len(exc.attempts)})
        return None
    return answer, context


async def run_staged(
    llm: LlmClient,
    bundle: Bundle,
    embed: Embed,
    scope: LlmScope,
    *,
    budget_tokens: int,
    check_document: DocumentCheck,
    citation_errors: CitationErrors,
    hint: str | None,
    fresh: bool,
    answers: str | None = None,
) -> tuple[LlmResult[SowDocument], SowContext, SowVerification | None]:
    """The SOW answer, the context its citations resolve against, and what could not be
    checked (DF-30): the modules that kept their draft features, or the first pass used as it
    is. None when everything was checked."""
    context = _with_answers(
        await build_context(bundle, embed, budget_tokens=budget_tokens, hint=hint), answers
    )
    first = await llm.run(
        ALIAS,
        PROMPT_ID,
        SowDocument,
        context.blocks,
        scope,
        validate=check_document(context),
        manifest_extra={**context.manifest, "stage": "PLAN"},
        fresh=fresh,
    )
    draft: dict[str, Any] = real_ids(first.output.model_dump(mode="json"), context)
    # FULL whatever the size: only the lookup of what the documents hold, never sent as it is.
    full = _with_answers(
        await build_context(bundle, embed, budget_tokens=2**62, hint=hint), answers
    )
    attempts = first.attempts
    # OUTLINE: the modules again, each naming the in-scope items it covers; none left uncovered
    outline = await _outline(
        llm,
        bundle,
        embed,
        scope,
        draft,
        budget_tokens=budget_tokens,
        citation_errors=citation_errors,
        hint=hint,
        fresh=fresh,
        answers=answers,
    )
    if outline is not None:
        planned, outline_context = outline
        attempts += planned.attempts
        draft["modules"] = [
            real_ids(m.model_dump(mode="json", exclude={"covers"}), outline_context)
            for m in planned.output.modules
        ]
    frame = {k: v for k, v in draft.items() if k != "features"}
    modules: list[dict[str, Any]] = draft["modules"]

    features: list[dict[str, Any]] = []
    expanded = 0
    unverified: list[str] = []  # DF-30: modules whose features stay the unchecked draft
    for n, module in enumerate(modules):
        module_id = str(module["id"])
        drafts = [f for f in draft["features"] if f["module_id"] == module_id]
        own = _with_answers(
            await build_context(
                bundle,
                embed,
                budget_tokens=max(budget_tokens // MODULE_BUDGET_DIVISOR, 1),
                hint=hint,
                queries={module_id: f"{module['name']}. {module['purpose']}"},
            ),
            answers,
        )
        kept = ("chunks", "entities", "masters", "goal", "hint", "answers")
        blocks = {k: own.blocks[k] for k in kept if own.blocks.get(k)} | {
            "sow": _json(frame),
            "module": _json({k: module[k] for k in ("id", "name", "purpose", "agent_role")}),
            "draft_features": _json(drafts),
            "next_module": str(modules[n + 1]["id"]) if n + 1 < len(modules) else "(none)",
        }
        # a scope of its own: the replay key is (workflow, activity, attempt, prompt), and every
        # module answers the same prompt
        module_scope = dataclasses.replace(
            scope, activity_id=f"{scope.activity_id}:features:{module_id}"
        )
        try:
            answer = await llm.run(
                ALIAS,
                FEATURES_PROMPT_ID,
                ModuleFeatures,
                blocks,
                module_scope,
                validate=check_features(own, module_id, citation_errors, blocks["sow"]),
                manifest_extra={**own.manifest, "stage": "FEATURES", "module_id": module_id},
                fresh=fresh,
            )
        except SchemaInvalidAfterRetries as exc:
            log.warning(
                "staged SOW: module kept its draft features",
                extra={"module_id": module_id, "answers": len(exc.attempts)},
            )
            features += drafts
            unverified.append(module_id)
            continue
        attempts += answer.attempts
        expanded += 1
        features += [real_ids(f.model_dump(mode="json"), own) for f in answer.output.features]

    # SBAM numbers the features (as `finalize` does): two module calls may answer the same ids
    counts: dict[str, int] = {}
    for feature in features:
        short = str(feature["module_id"]).removeprefix("M-")
        counts[short] = counts.get(short, 0) + 1
        feature["id"] = f"F-{short}-{counts[short]}"
    merged = SowDocument.model_validate({**draft, "features": features})
    errors = check_document(full)(merged)
    if errors:  # cannot happen when every answer passed its own check; never trade a valid SOW
        log.warning("staged SOW: merged document failed its check", extra={"errors": len(errors)})
        return first, context, SowVerification(first_pass_used=True)
    log.info(
        "staged SOW",
        extra={"modules": len(modules), "expanded": expanded, "features": len(features)},
    )
    verification = SowVerification(unverified_modules=unverified) if unverified else None
    return dataclasses.replace(first, output=merged, attempts=attempts), full, verification
