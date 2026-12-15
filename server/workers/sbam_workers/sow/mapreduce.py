"""Per-document map/reduce SOW generation (#884, `SOW_GENERATION_MODE=map_reduce`).

  MAP     one `sbam-sow` call per document version, over that document's passages only, answering a
          `DocumentDigest` (facts + the passages that state them). The messages hold nothing but
          the document, so an unchanged document is a derivative-cache hit (#419) and adding a
          document costs one new map call, not a new SOW.
  REDUCE  one `sbam-sow` call over the digests (plus masters, goal and hint) answering the
          `SowDocument`.

Citation integrity (ADR 0001, ADR 0008): a digest never replaces a document for the check. The
digest's refs are checked against the document they were made from, and the reduce answer's
citations are checked against `full`, the ORIGINAL bundle's context: a citation passes only when
its ref exists in the original documents and belongs to the document version cited.
"""

import dataclasses
import re
import uuid
from collections.abc import Callable
from typing import Final

from sbam_contracts.okf import OkfChunk, OkfEntity
from sbam_contracts.sow import DigestPoint, DocumentDigest, SowDocument

from sbam_workers.llm.client import LlmClient, LlmResult
from sbam_workers.llm.store import LlmScope
from sbam_workers.sow.context import Bundle, Embed, SowContext, build_context

ALIAS: Final = "sbam-sow"
DIGEST_PROMPT_ID: Final = "sow-digest"
REDUCE_PROMPT_ID: Final = "sow-reduce"
_SAFE_ID = re.compile(r"^[A-Za-z0-9#:._-]{1,80}$")


def documents_of(bundle: Bundle) -> dict[uuid.UUID, Bundle]:
    """One bundle per document version that has a readable passage, in bundle order: its chunks,
    and the entities it sources (each with only that document's source refs). No masters, goal or
    hint, so none of them is part of a map call's cache key."""
    chunks: dict[uuid.UUID, list[OkfChunk]] = {}
    for c in bundle.chunks:
        if c.text.strip() and not c.unreadable:
            chunks.setdefault(c.document_version_id, []).append(c)
    out: dict[uuid.UUID, Bundle] = {}
    for doc, own in chunks.items():
        entities: list[OkfEntity] = []
        for e in bundle.entities:
            refs = [r for r in e.source_refs if r.document_version_id == doc]
            if refs:
                entities.append(e.model_copy(update={"source_refs": refs}))
        out[doc] = Bundle(own, entities, bundle.relations)
    return out


def check_digest(
    context: SowContext, document_id: uuid.UUID
) -> Callable[[DocumentDigest], tuple[str, ...]]:
    """The digest is of this document, and every ref in it was sent for this document."""

    def check(digest: DocumentDigest) -> tuple[str, ...]:
        errors: list[str] = []
        if digest.document_version_id != document_id:
            errors.append("document_version_id: CITATION_DOCUMENT_MISMATCH")
        for i, point in enumerate(digest.points):
            for ref in point.okf_ref_ids:
                docs = context.citable.get(context.resolve(ref))
                if docs is None or document_id not in docs:
                    shown = ref if _SAFE_ID.match(ref) else "<id>"
                    errors.append(f"points.{i}.okf_ref_ids: UNKNOWN_CITATION {shown}")
        return tuple(dict.fromkeys(errors))

    return check


def _real_ids(digest: DocumentDigest, context: SowContext) -> DocumentDigest:
    """The digest with the OKF ids behind the short ids the model cited."""
    points = [
        DigestPoint(text=p.text, okf_ref_ids=[context.resolve(r) for r in p.okf_ref_ids])
        for p in digest.points
    ]
    return DocumentDigest(document_version_id=digest.document_version_id, points=points)


def render_digests(digests: list[DocumentDigest], full: SowContext) -> tuple[str, dict[str, str]]:
    """The `digests` block, and the short ids (`r1`, ...) it uses mapped to OKF ids. Each point
    shows the location of every ref as the original bundle has it."""
    short: dict[str, str] = {}
    ids: dict[str, str] = {}
    blocks: list[str] = []
    for d in digests:
        lines = [f"[document {d.document_version_id}]"]
        for p in d.points:
            shown = []
            for ref in p.okf_ref_ids:
                if ref not in ids:
                    ids[ref] = f"r{len(ids) + 1}"
                    short[ids[ref]] = ref
                where = full.locations.get((ref, d.document_version_id), {})
                shown.append(" ".join([ids[ref], *(f"{k}={v}" for k, v in where.items())]))
            lines.append(f"- {p.text} [{'; '.join(shown)}]")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) or "(none)", short


async def run_map_reduce(
    llm: LlmClient,
    bundle: Bundle,
    embed: Embed,
    scope: LlmScope,
    *,
    budget_tokens: int,
    check_document: Callable[[SowContext], Callable[[SowDocument], tuple[str, ...]]],
    hint: str | None,
    fresh: bool,
    answers: str | None = None,
) -> tuple[LlmResult[SowDocument], SowContext]:
    """The SOW answer and the context its citations were checked against (the original bundle's)."""
    # FULL whatever the size: it is only the lookup of what the documents hold, never sent as it is.
    full = await build_context(bundle, embed, budget_tokens=2**62, hint=hint)
    if answers:  # the reduce step writes the SOW (and `checked` is a copy of `full`): digests don't
        full.blocks["answers"] = answers
    digests: list[DocumentDigest] = []
    calls: list[str] = []
    # ponytail: one document at a time; gather with a small semaphore if map latency matters.
    for doc, doc_bundle in documents_of(bundle).items():
        context = await build_context(doc_bundle, embed, budget_tokens=budget_tokens)
        blocks = {k: context.blocks[k] for k in ("chunks", "entities")}
        # a scope of its own: the replay key is (workflow, activity, attempt, prompt), and every
        # document answers the same prompt. Not `fresh`: a Regenerate asks the SOW again, the
        # documents' digests stay (an admin can invalidate one, #665).
        own = dataclasses.replace(scope, activity_id=f"{scope.activity_id}:digest:{doc}")
        digest_result = await llm.run(
            ALIAS,
            DIGEST_PROMPT_ID,
            DocumentDigest,
            blocks,
            own,
            validate=check_digest(context, doc),
            manifest_extra={**context.manifest, "document_version_id": str(doc)},
        )
        digests.append(_real_ids(digest_result.output, context))
        calls.append(str(digest_result.llm_call_id))

    text, short = render_digests(digests, full)
    # What the reduce step may cite is what the digests carried, each ref under the documents whose
    # digest carried it, never the whole bundle: `resolve` passes an unknown id through, so a raw
    # OKF id no digest had would otherwise pass (it is in the documents; reduce never saw it).
    carried: dict[str, set[uuid.UUID]] = {}
    for d in digests:
        for p in d.points:
            for ref in p.okf_ref_ids:
                if d.document_version_id in full.citable.get(ref, frozenset()):
                    carried.setdefault(ref, set()).add(d.document_version_id)
    # the model cites `r1`; the check resolves it
    checked = dataclasses.replace(
        full, refs=short, citable={r: frozenset(docs) for r, docs in carried.items()}
    )
    reduce_blocks = {"digests": text, "masters": full.blocks["masters"]}
    reduce_blocks |= {k: full.blocks[k] for k in ("goal", "hint", "answers") if k in full.blocks}
    reduced = await llm.run(
        ALIAS,
        REDUCE_PROMPT_ID,
        SowDocument,
        reduce_blocks,
        scope,
        validate=check_document(checked),
        manifest_extra={
            "mode": "MAP_REDUCE",
            "documents": len(digests),
            "points": sum(len(d.points) for d in digests),
            "digest_calls": calls,
            **{k: v for k, v in full.manifest.items() if k == "goal_sha256"},
        },
        fresh=fresh,
    )
    return reduced, checked
