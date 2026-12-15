"""Relevance evidence cites the block that matched, with that block's own similarity.

Chunks (up to ~1200 chars of prose) are what is RANKED, so level and score come from chunk
similarities. But a chunk's location is its first block's and its text starts at the chunk start,
so citing the chunk named text the goal never matched. The top chunks' blocks are now scored and
the best block is cited. Pure functions, hand-made vectors, so similarities can be fractional.
"""

import asyncio
import uuid
from collections.abc import Sequence

from sbam_contracts.okf import Location, OkfChunk
from sbam_workers.ingest import relevance as rel
from sbam_workers.knowledge.okf import Piece

DVID = uuid.uuid4()
GOAL = [1.0, 0.0]
EMBEDDINGS = {  # text -> vector; cosine with GOAL is the first component over the norm
    "filler a": [0.1, 1.0],
    "PFMEA row": [1.0, 0.1],
    "filler b": [0.2, 1.0],
    "alone": [0.5, 0.5],
}


def loc(n: int) -> Location:
    return Location(line=n)


def chunk(n: int, *texts: str) -> OkfChunk:
    return OkfChunk(
        id=f"{DVID}#c{n}", document_version_id=DVID, location=loc(1), text=" ".join(texts)
    )


class Embedder:
    def __init__(self) -> None:
        self.asked: list[list[str]] = []

    async def __call__(self, texts: Sequence[str], version: uuid.UUID | None) -> list[list[float]]:
        self.asked.append(list(texts))
        return [EMBEDDINGS[t] for t in texts]


MULTI = [Piece(loc(1), "filler a"), Piece(loc(2), "PFMEA row"), Piece(loc(3), "filler b")]
ONE = [Piece(loc(9), "alone")]


def test_the_best_block_of_a_multi_block_chunk_is_cited_not_its_first() -> None:
    embed = Embedder()
    vectors = [[0.9, 0.3]]  # the chunk's own vector: ranks it
    cited = asyncio.run(rel.cite_best_blocks(embed, [MULTI], vectors, [0], GOAL, DVID))
    assert (cited[0].location, cited[0].text) == (loc(2), "PFMEA row")
    # the block's OWN similarity, not the chunk's (0.95...) and not a neighbour's
    assert round(cited[0].similarity, 3) == round(1.0 / (1.0**2 + 0.1**2) ** 0.5, 3)
    assert embed.asked == [["filler a", "PFMEA row", "filler b"]]


def test_a_single_block_chunk_is_cited_as_itself_with_no_embedding() -> None:
    embed = Embedder()
    cited = asyncio.run(rel.cite_best_blocks(embed, [ONE], [[0.5, 0.5]], [0], GOAL, DVID))
    assert (cited[0].location, cited[0].text) == (loc(9), "alone")
    assert round(cited[0].similarity, 3) == 0.707  # the chunk's vector, reused
    assert embed.asked == []  # nothing to ask: this is the cost bound for tiny chunks


def test_only_the_top_chunks_blocks_are_embedded() -> None:
    embed = Embedder()
    asyncio.run(rel.cite_best_blocks(embed, [MULTI, MULTI], [[1, 0], [0, 1]], [0], GOAL, DVID))
    assert embed.asked == [["filler a", "PFMEA row", "filler b"]]  # only chunk 0 was in `top`


def test_a_tie_keeps_the_first_block() -> None:
    embed = Embedder()
    same = [Piece(loc(1), "filler a"), Piece(loc(2), "filler a")]
    cited = asyncio.run(rel.cite_best_blocks(embed, [same], [[0.1, 1.0]], [0], GOAL, DVID))
    assert cited[0].location == loc(1)


def test_judge_cites_the_block_but_level_and_score_still_come_from_the_chunk() -> None:
    chunks = [chunk(0, "filler a", "PFMEA row", "filler b")]
    vectors = [[0.9, 0.3]]
    plain, plain_ev = rel.judge(chunks, vectors, GOAL)
    cited = asyncio.run(rel.cite_best_blocks(Embedder(), [MULTI], vectors, [0], GOAL, DVID))
    answer, evidence = rel.judge(chunks, vectors, GOAL, cited)
    assert (answer.level, answer.score) == (plain.level, plain.score)  # scoring unchanged
    assert (
        plain_ev[0].location == "line 1" and "filler a" in plain_ev[0].snippet
    )  # the old citation
    assert evidence[0].location == "line 2" and evidence[0].snippet == "PFMEA row"
    assert answer.reason.startswith("Best match in line 2 (similarity ")
    assert evidence[0].similarity != plain_ev[0].similarity  # the cited text's own number


def test_the_reason_and_evidence_agree_on_the_similarity_shown() -> None:
    chunks = [chunk(0, "filler a", "PFMEA row", "filler b")]
    cited = asyncio.run(rel.cite_best_blocks(Embedder(), [MULTI], [[0.9, 0.3]], [0], GOAL, DVID))
    answer, evidence = rel.judge(chunks, [[0.9, 0.3]], GOAL, cited)
    assert f"(similarity {evidence[0].similarity:.2f})" in answer.reason
