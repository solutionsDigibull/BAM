import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, describe, expect, test, vi } from "vitest";

import { createSbamApi } from "../http/sbamApi";
import { resetSnapshotCache } from "../http/snapshot";
import { SyncView } from "./KnowledgeSync";
import { ragPipeline, setRagActions, setRagState, type KnowledgeStatus } from "./ragPipeline";
import { knowledgeFailureText } from "./stop-cause";

vi.mock("./KnowledgeDiffPanel", () => ({ KnowledgeDiffPanel: () => null }));

const zero = { documents: 1, chunks: 0, entities: 0, relations: 0 };
const show = (status: KnowledgeStatus, runId = "kv1") =>
  act(() => setRagState({ loaded: true, runId, version: 1, status, startedAt: "2026-11-27T10:00:00Z", counts: zero }));

type Call = { url: string; init: RequestInit };
function api(status: number, body: unknown = {}): Call[] {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init: RequestInit) => {
      calls.push({ url: String(url), init });
      return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/problem+json" } });
    }),
  );
  createSbamApi("p1");
  return calls;
}

const stopButton = () => screen.getByRole("button", { name: "Stop the knowledge build" });
async function confirmStop() {
  fireEvent.click(stopButton());
  fireEvent.click(await screen.findByRole("button", { name: "Stop build" }));
}

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function showModal() { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close = function close() { this.removeAttribute("open"); };
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  setRagActions({});
  setRagState({ loaded: false }); // the store is module state: no stop request leaks into the next test
  resetSnapshotCache();
});

describe("Stop a running knowledge build (#1199)", () => {
  test("t1199_stop_visible_only_while_building", () => {
    setRagActions({ stop: async () => "accepted" });
    show("BUILDING");
    render(<SyncView />);
    expect(stopButton()).toBeTruthy();
    for (const status of ["READY", "FAILED", "OUTDATED"] as const) {
      show(status);
      expect(screen.queryByRole("button", { name: /Stop the knowledge build/ })).toBeNull();
    }
    setRagActions({});
    show("BUILDING");
    expect(screen.queryByRole("button", { name: /Stop the knowledge build/ })).toBeNull(); // no host action, no button
  });

  test("t1199_confirm_then_post_cancel_with_idempotency_key", async () => {
    const calls = api(202, { id: "kv1", status: "BUILDING" });
    show("BUILDING");
    render(<SyncView />);
    fireEvent.click(stopButton());
    expect(calls).toEqual([]); // nothing is sent before the FDE confirms
    expect(screen.getByText("Stop this knowledge build? You can rebuild afterwards.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Stop build" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    const [call] = calls;
    expect(call!.url).toContain("projects/p1/knowledge/kv1/cancel");
    expect(call!.init.method).toBe("POST");
    const key = new Headers(call!.init.headers).get("Idempotency-Key");
    expect(key).toMatch(/^[0-9a-f-]{36}$/);
  });

  test("t1199_stopping_disables_button", async () => {
    api(202, { id: "kv1", status: "BUILDING" });
    show("BUILDING");
    render(<SyncView />);
    await confirmStop();
    const button = await screen.findByRole("button", { name: "Stopping the knowledge build" });
    expect(button.textContent).toBe("Stopping…");
    expect(button.getAttribute("aria-disabled")).toBe("true");
    await waitFor(() => expect(screen.queryByRole("button", { name: "Stop build" })).toBeNull()); // dialog closed
    fireEvent.click(button);
    expect(screen.queryByRole("button", { name: "Stop build" })).toBeNull(); // no second dialog
    show("BUILDING"); // the next poll: still building, still stopping
    expect(screen.getByRole("button", { name: "Stopping the knowledge build" })).toBeTruthy();
    show("FAILED"); // the worker ended it
    expect(screen.queryByRole("button", { name: /knowledge build/ })).toBeNull();
    expect(ragPipeline.getState().stopping).toBe(false);
  });

  test("t1199_409_is_treated_as_finished_no_error", async () => {
    api(409, { code: "INVALID_TRANSITION", detail: "The knowledge build is not running (status READY)." });
    show("BUILDING");
    render(<SyncView />);
    await confirmStop();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Stop build" })).toBeNull()); // dialog closed
    expect(screen.queryByText(/not running/)).toBeNull(); // no error banner
    expect(ragPipeline.getState().stopping).toBe(false); // the next poll shows how it ended
  });

  test("t1199_other_failures_stay_in_the_dialog", async () => {
    api(500, { code: "INTERNAL", detail: "Something broke." });
    show("BUILDING");
    render(<SyncView />);
    await confirmStop();
    expect(await screen.findByText("Something broke.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Stop build" })).toBeTruthy(); // can try again
  });

  test("t1199_cancelled_cause_message", () => {
    expect(knowledgeFailureText("KnowledgeBuildCancelled")).toBe("You stopped this build. Rebuild to try again.");
  });
});
