// Verify (2.3, #1487): the model's questions and answers from the newest readable knowledge version, as a chat.
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Refine } from "@refinedev/core";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { KnowledgeVersionList, KnowledgeVersionSummary, KnowledgeVerifyOut } from "@/contracts";

import { type BamApi, dataProvider, setBamApi } from "../api/adapter";
import { VerifyView } from "./Verify";

const version = (over: Partial<KnowledgeVersionSummary> = {}) =>
  ({ id: "kv2", version: 2, status: "READY", created_at: "2026-12-09T08:00:00Z", coverage: {}, ...over }) as unknown as KnowledgeVersionSummary;
const list = (...v: KnowledgeVersionSummary[]) => ({ versions: v }) as KnowledgeVersionList;
const PAIRS = [
  { question: "Which line does Press 1 feed?", answer: "Press 1 feeds Line 1." },
  { question: "When does shift A start?", answer: "Shift A starts at 6." },
];
const out = (verification: KnowledgeVerifyOut["verification"] = null): KnowledgeVerifyOut =>
  ({ knowledge_version_id: "kv2", version: 2, status: "READY", verification }) as KnowledgeVerifyOut;
const ready = (generated_at = "2026-12-09T10:00:00Z") => ({ state: "READY" as const, pairs: PAIRS, generated_at, error: null });

const install = (api: Partial<BamApi>) => setBamApi(api as unknown as BamApi);
const wrap = () =>
  render(
    <div className="bam-wb">
      <Refine dataProvider={dataProvider} options={{ disableTelemetry: true, reactQuery: { clientConfig: { defaultOptions: { queries: { retry: false } } } } }}>
        <VerifyView />
      </Refine>
    </div>,
  );
afterEach(() => {
  cleanup();
  setBamApi(null);
  vi.useRealTimers();
});

describe("Verify (2.3, #1487)", () => {
  test("test_1487_c01_stored_pairs_show_as_a_chat_question_then_answer", async () => {
    const getKnowledgeVerify = vi.fn(async () => out(ready()));
    install({ getKnowledgeVersions: async () => list(version({ id: "kv1", version: 1 }), version()), getKnowledgeVerify });
    wrap();
    const chat = await screen.findByRole("list", { name: "Questions and answers" });
    const pairs = within(chat).getAllByRole("listitem");
    expect(pairs).toHaveLength(2);
    expect(pairs[0]!.querySelector(".vf-q")?.textContent).toContain("Which line does Press 1 feed?");
    expect(pairs[0]!.querySelector(".vf-a")?.textContent).toContain("Press 1 feeds Line 1.");
    expect(getKnowledgeVerify).toHaveBeenCalledWith("kv2"); // the newest readable version
    expect(screen.getByRole("button", { name: /Regenerate/ })).toBeTruthy();
  });

  test("test_1487_c02_generate_starts_a_run_and_shows_the_pairs_when_they_arrive", async () => {
    let stored: KnowledgeVerifyOut = out(null);
    const startKnowledgeVerify = vi.fn(async () => {
      stored = out(ready());
      return { run: {} } as never;
    });
    install({ getKnowledgeVersions: async () => list(version()), getKnowledgeVerify: async () => stored, startKnowledgeVerify });
    wrap();
    fireEvent.click(await screen.findByRole("button", { name: /Generate questions/ }));
    expect(startKnowledgeVerify).toHaveBeenCalledWith("kv2");
    expect(await screen.findByRole("list", { name: "Questions and answers" }, { timeout: 4000 })).toBeTruthy();
  });

  test("test_1487_c03_a_failed_run_says_why_and_offers_another_try", async () => {
    install({
      getKnowledgeVersions: async () => list(version()),
      getKnowledgeVerify: async () => out({ state: "FAILED", pairs: [], error: "EMPTY_GRAPH", generated_at: "2026-12-09T10:00:00Z" }),
    });
    wrap();
    expect(await screen.findByText(/The graph has no entities or text to ask about/)).toBeTruthy();
    expect(screen.getByRole("button", { name: /Regenerate/ })).toBeTruthy();
  });

  test("test_1487_c04_no_readable_version_and_a_refused_start_are_explained", async () => {
    install({ getKnowledgeVersions: async () => list(version({ status: "BUILDING" })) });
    wrap();
    expect(await screen.findByText("No knowledge yet")).toBeTruthy();
    cleanup();
    const refused = Object.assign(new Error("x"), { statusCode: 409, problem: { detail: "The knowledge version is not ready." } });
    install({ getKnowledgeVersions: async () => list(version()), getKnowledgeVerify: async () => out(null), startKnowledgeVerify: async () => { throw refused } });
    wrap();
    fireEvent.click(await screen.findByRole("button", { name: /Generate questions/ }));
    await waitFor(() => expect(screen.getByText("The knowledge version is not ready.")).toBeTruthy());
  });
});
