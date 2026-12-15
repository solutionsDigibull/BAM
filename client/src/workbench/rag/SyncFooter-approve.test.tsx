// Sync (2.5) has two actions: Rebuild (or Start) and Approve, which opens Index without starting a new build.
import { Refine } from "@refinedev/core";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { dataProvider } from "../api/adapter";

const ragState = vi.hoisted(() => ({ current: { runId: null as string | null, steps: [] as { key: string; label: string; status: string }[] } }));
const goScreen = vi.hoisted(() => vi.fn());
const start = vi.hoisted(() => vi.fn());
vi.mock("./ragPipeline", async orig => {
  const real = await orig<typeof import("./ragPipeline")>();
  return {
    ...real,
    useRag: (sel: (s: unknown) => unknown) => sel(ragState.current),
    ragPipeline: { ...real.ragPipeline, canStart: () => true, start },
  };
});
vi.mock("../lib/route", async orig => ({ ...(await orig<typeof import("../lib/route")>()), goScreen }));

import { SyncFooter } from "./KnowledgeSync";

beforeEach(() => {
  goScreen.mockClear();
  start.mockClear();
  ragState.current = { runId: "run-1", steps: [{ key: "graph", label: "Graph", status: "done" }] };
});
afterEach(cleanup);

// useFeatureGate (used by SyncFooter) needs a Refine/react-query context even when no gating is
// under test here; nothing below asserts on it, and an unset BamApi fails the fetch open (#1549).
const renderFooter = () =>
  render(
    <Refine
      dataProvider={dataProvider}
      options={{
        disableTelemetry: true,
        reactQuery: { clientConfig: { defaultOptions: { queries: { retry: false } } } },
      }}
    >
      <SyncFooter />
    </Refine>,
  );

describe("Sync shows Rebuild and Approve", () => {
  test("test_sync_approve_and_rebuild_are_both_shown", () => {
    renderFooter();
    expect(screen.getByRole("button", { name: /Rebuild/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Approve/ })).toBeTruthy();
  });

  test("test_sync_approve_opens_index_without_a_new_build", () => {
    renderFooter();
    fireEvent.click(screen.getByRole("button", { name: /Approve/ }));
    expect(goScreen).toHaveBeenCalledWith("2.1");
    expect(start).not.toHaveBeenCalled();
  });

  test("test_sync_approve_waits_for_a_first_knowledge_version", () => {
    ragState.current = { runId: null, steps: [] };
    renderFooter();
    const approve = screen.getByRole("button", { name: /Approve/ });
    expect(approve.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(approve);
    expect(goScreen).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: /Start/ })).toBeTruthy();
  });

  test("test_sync_rebuild_still_starts_a_build_and_opens_index", () => {
    renderFooter();
    fireEvent.click(screen.getByRole("button", { name: /Rebuild/ }));
    expect(start).toHaveBeenCalledOnce();
    expect(goScreen).toHaveBeenCalledWith("2.1");
  });
});
