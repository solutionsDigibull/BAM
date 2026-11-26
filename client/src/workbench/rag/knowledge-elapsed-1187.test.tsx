import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { buildSnapshot, resetSnapshotCache } from "../http/snapshot";
import { RAG_ROUTES } from "../lib/route";
import { SyncView } from "./KnowledgeSync";
import { fmtElapsed, ragPipeline, setRagState, stepsOf } from "./ragPipeline";
import { RagScreen } from "./RagScreens";

// KnowledgeDiffPanel reads the API; the sync screen test is about the build steps only.
vi.mock("./KnowledgeDiffPanel", () => ({ KnowledgeDiffPanel: () => null }));

const START = "2026-11-26T10:00:00Z";
const zero = { documents: 2, chunks: 0, entities: 0, relations: 0 };
const building = () =>
  setRagState({
    loaded: true,
    runId: "kv1",
    version: 1,
    status: "BUILDING",
    startedAt: START,
    counts: zero,
    docs: [{ id: "d1", title: "rfq.pdf", status: "PENDING", chunks: 0, entities: 0 }],
  });

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  resetSnapshotCache();
});

describe("a long knowledge build says it is still working and for how long (#1187, BUG-12)", () => {
  test("test_1187_t01_the_running_step_carries_the_build_start_and_no_other_step_does", () => {
    const steps = stepsOf("BUILDING", zero, undefined, undefined, START);
    expect(steps.map((s) => [s.status, s.since])).toEqual([
      ["running", START],
      ["queued", undefined],
      ["queued", undefined],
    ]);
    expect(stepsOf("READY", { ...zero, chunks: 5, entities: 2, relations: 1 }, undefined, undefined, START).some((s) => s.since)).toBe(false);
  });

  test("test_1187_t02_elapsed_time_in_words", () => {
    expect(fmtElapsed(20_000)).toBe("under a minute");
    expect(fmtElapsed(8 * 60_000 + 5_000)).toBe("8 min");
    expect(fmtElapsed(65 * 60_000)).toBe("1 h 5 min");
    expect(fmtElapsed(120 * 60_000)).toBe("2 h");
  });

  test("test_1187_t03_the_build_screen_shows_still_working_with_elapsed_time_that_advances", () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    vi.setSystemTime(new Date("2026-11-26T10:08:10Z"));
    building();
    render(<RagScreen path={RAG_ROUTES.graph} />);
    expect(screen.getByText(/Still working · 8 min elapsed/)).toBeTruthy();
    expect(screen.getByText(/counted when the build finishes/)).toBeTruthy();
    act(() => {
      vi.advanceTimersByTime(60_000);
    });
    expect(screen.getByText(/Still working · 9 min elapsed/)).toBeTruthy();
  });

  test("test_1187_t04_document_rows_do_not_show_zero_counts_while_building_and_show_real_ones_after", () => {
    building();
    render(<SyncView />);
    expect(screen.getByText("Counted when the build finishes")).toBeTruthy();
    expect(screen.queryByText("0 chunks · 0 entities")).toBeNull();
    expect(screen.getByText(/Still working/)).toBeTruthy();
    cleanup();
    act(() =>
      setRagState({
        loaded: true,
        runId: "kv1",
        version: 1,
        status: "READY",
        startedAt: START,
        counts: { documents: 1, chunks: 437, entities: 110, relations: 40 },
        docs: [{ id: "d1", title: "rfq.pdf", status: "INCLUDED", chunks: 437, entities: 110 }],
      }),
    );
    render(<SyncView />);
    expect(screen.getByText("437 chunks · 110 entities")).toBeTruthy();
    expect(screen.queryByText(/Still working/)).toBeNull();
  });

  test("test_1187_t05_the_snapshot_passes_the_version_start_to_the_store", async () => {
    const project = "11111111-1111-4111-8111-111111111111";
    const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        const path = url.replace("/api/proxy/api/v1/", "");
        if (path.startsWith(`projects/${project}/documents`)) return json({ items: [], next_cursor: null });
        if (path === `projects/${project}/pipeline`) return json({ state: "KNOWLEDGE_BUILDING", steps: [], counts: { uploaded: 0, parsed: 0, rejected: 0, failed: 0 } });
        if (path === `projects/${project}/knowledge`) return json({ versions: [{ id: "kv1", version: 1, status: "BUILDING", coverage: {}, created_at: START }] });
        if (path.includes("/graph")) return json({ knowledge_version_id: "kv1", status: "BUILDING", nodes: [], edges: [], total_estimate: 0 });
        throw new Error(`unexpected request ${url}`);
      }),
    );
    await buildSnapshot(project);
    expect(ragPipeline.getState().startedAt).toBe(START);
    expect(ragPipeline.getState().steps[0]).toMatchObject({ status: "running", since: START });
  });
});
