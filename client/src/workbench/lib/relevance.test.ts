import { describe, expect, test } from "vitest";

import type { DocumentRelevance } from "@/contracts";

import { lowRelevanceCount, lowRelevanceHint, relevanceCell, similarityText } from "./relevance";

const scored: DocumentRelevance = {
  level: "HIGH",
  score: 88,
  reason: "Lists every product with its unit price.",
  goal_sha256: "a".repeat(64),
  scored_at: "2026-11-17T09:00:00Z",
};

describe("the Upload Confidence cell is the backend's relevance to the goal (#802)", () => {
  test("test_802_t40_a_scored_file_shows_its_level_score_and_reason", () => {
    expect(relevanceCell({ state: "ready", parsed: true, relevance: scored }, true)).toEqual({
      kind: "score",
      level: "HIGH",
      label: "High",
      score: 88,
      reason: "Lists every product with its unit price.",
    });
  });

  test("test_802_t41_every_step_before_the_score_is_shown", () => {
    expect(relevanceCell({ state: "uploading" }, true)).toMatchObject({ label: "Uploading…" });
    expect(relevanceCell({ state: "checking" }, true)).toMatchObject({ label: "Checking…" });
    expect(relevanceCell({ state: "failed", relevance: scored }, true)).toBeNull(); // listed under Needs attention
  });

  test("test_802_t42_without_an_answer_the_cell_says_why", () => {
    expect(relevanceCell({ state: "ready", parsed: true }, false)).toMatchObject({ label: "Set a goal" });
    expect(relevanceCell({ state: "ready", parsed: false }, true)).toMatchObject({ label: "Reading…" });
    expect(relevanceCell({ state: "ready", parsed: true }, true)).toMatchObject({ label: "Scoring…" });
  });

  test("test_802_t43_a_score_from_an_earlier_goal_is_still_shown_until_rescored", () => {
    // The backend re-scores after a goal save; until then the earlier answer is better than none.
    expect(relevanceCell({ state: "ready", parsed: true, relevance: scored }, false)).toMatchObject({ label: "High" });
  });
});

describe("Relevance v2: an embedding score shows its evidence; an LLM score is unchanged (#1016)", () => {
  const evidence = [
    { location: "sheet PCP, cell D3", snippet: "Control plan: crimp height", similarity: 0.514 },
    { location: "sheet PFD, cell D2", snippet: "Process flow: strip, crimp", similarity: 0.48 },
  ];
  const embedded: DocumentRelevance = {
    ...scored,
    level: "MEDIUM",
    score: 50,
    reason: "Best match in sheet PCP, cell D3 (similarity 0.51): Control plan: crimp height",
    method: "embedding",
    embed_model: "text-embedding-3-small",
    evidence,
  };

  test("test_1016_b4_an_embedding_row_carries_its_method_and_evidence", () => {
    expect(relevanceCell({ state: "ready", parsed: true, relevance: embedded }, true)).toEqual({
      kind: "score",
      level: "MEDIUM",
      label: "Medium",
      score: 50,
      reason: embedded.reason,
      method: "embedding",
      evidence,
    });
  });

  test("test_1016_b4_an_llm_row_looks_exactly_as_before", () => {
    const llm = { ...scored, method: "llm" as const, evidence: [] };
    const before = relevanceCell({ state: "ready", parsed: true, relevance: scored }, true);
    expect(relevanceCell({ state: "ready", parsed: true, relevance: llm }, true)).toEqual(before);
    expect(before).not.toHaveProperty("evidence");
  });

  test("test_1016_b4_similarity_shows_two_decimals", () => {
    expect(similarityText(0.514)).toBe("0.51");
    expect(similarityText(1)).toBe("1.00");
  });

  test("test_1016_b4_the_hint_counts_low_files_only", () => {
    const low = { ...scored, level: "LOW" as const, score: 10 };
    expect(lowRelevanceCount([scored, low, undefined, null, low])).toBe(2);
    expect(lowRelevanceHint(0)).toBeNull();
    expect(lowRelevanceHint(1)).toBe("1 file is LOW relevance. Review it in Upload before building knowledge?");
    expect(lowRelevanceHint(3)).toBe("3 files are LOW relevance. Review them in Upload before building knowledge?");
  });
});
