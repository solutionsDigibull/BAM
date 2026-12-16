import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { api, setBamApi, type BamApi } from "../api/adapter";
import type { Snapshot } from "../api/types";
import { getDrafts, setCodeDraft, setDraftScope, setDrafts } from "./drafts";
import { setRunHistoryScope, useRunHistory, useRuns } from "./runHistory";
import { getUi, setUi, setUiPrivateScope, trackerStorage, uppy } from "./store";
import { initialStatuses } from "../tracker/trackerConfig";

afterEach(() => {
  setDraftScope(null, null); setDrafts({ code: {}, manifest: undefined });
  setRunHistoryScope(null, null); setUiPrivateScope(null, null);
  setBamApi(null); uppy.cancelAll(); sessionStorage.clear(); localStorage.clear();
});

test("code/manifest drafts recover only within their actor/workspace and project", () => {
  setDraftScope("owner-a", "project-a");
  setCodeDraft("main.py", "private code"); setDrafts({ manifest: "private manifest" });
  setDraftScope("owner-a", "project-b");
  expect(getDrafts()).toEqual({ code: {} });
  setDraftScope("owner-a", "project-a");
  expect(getDrafts()).toEqual({ code: { "main.py": "private code" }, manifest: "private manifest" });
  setDraftScope("owner-b", "project-a");
  expect(getDrafts()).toEqual({ code: {} });
  setDraftScope(null, "project-a"); setCodeDraft("main.py", "memory only");
  setDraftScope(null, "project-b");
  expect(getDrafts()).toEqual({ code: {} });
});

test("private intake notes switch with the project while visual preferences remain shared", () => {
  localStorage.setItem("bam-fde-goals", "unowned legacy goal");
  setUiPrivateScope("owner-a", "project-a");
  expect(getUi().fdeGoals).toBe("");
  setUi({ theme: "dark", fdeGoals: "private goal", notes: [{ id: "1", text: "private note", at: "2026-12-13" }],
    rejected: [{ name: "private.pdf", reason: "invalid", at: "2026-12-13" }] });
  setUiPrivateScope("owner-a", "project-b");
  expect(getUi().fdeGoals).toBe(""); expect(getUi().notes).toEqual([]); expect(getUi().rejected).toEqual([]);
  expect(getUi().theme).toBe("dark");
  setUiPrivateScope("owner-a", "project-a");
  expect(getUi().fdeGoals).toBe("private goal"); expect(getUi().notes[0]?.text).toBe("private note");
  setUiPrivateScope("owner-b", "project-a");
  expect(getUi().notes).toEqual([]);
  expect(localStorage.getItem("bam-fde-goals")).toBeNull();
});

test("a captured API operation cannot retarget a different project", async () => {
  const first = vi.fn().mockResolvedValue({}); const second = vi.fn().mockResolvedValue({});
  setBamApi({ getSnapshot: first } as unknown as BamApi);
  const captured = api.getSnapshot;
  setBamApi({ getSnapshot: second } as unknown as BamApi);
  await captured(); await api.getSnapshot();
  expect(first).toHaveBeenCalledTimes(1); expect(second).toHaveBeenCalledTimes(1);
});

test("queued uploads stop at a context change and late responses cannot enter the next project", async () => {
  setUiPrivateScope("owner-a", "project-a");
  const finish: ((value: unknown) => void)[] = [];
  const first = vi.fn(() => new Promise(resolve => finish.push(resolve)));
  const second = vi.fn();
  setBamApi({ uploadFile: first } as unknown as BamApi);
  for (let i = 0; i < 5; i++) uppy.addFile({ name: `context-${i}.md`, type: "text/markdown", data: new Blob(["fixture"]) });
  const pending = uppy.upload();
  await waitFor(() => expect(first).toHaveBeenCalledTimes(3));
  setBamApi({ uploadFile: second } as unknown as BamApi);
  setUiPrivateScope("owner-a", "project-b");
  expect(uppy.getFiles()).toEqual([]);
  finish.forEach(resolve => resolve({}));
  await pending;
  expect(first).toHaveBeenCalledTimes(3);
  expect(second).not.toHaveBeenCalled();
  expect(getUi().rejected).toEqual([]);
});

test("manual progress belongs to the current actor and project", async () => {
  const statuses = { ...initialStatuses(), "1.1": "done" as const };
  setUiPrivateScope("owner-a", "project-a");
  await trackerStorage.save(statuses);
  setUiPrivateScope("owner-a", "project-b");
  expect((await trackerStorage.load()).statuses["1.1"]).toBe("not_started");
  setUiPrivateScope("owner-a", "project-a");
  expect((await trackerStorage.load()).statuses["1.1"]).toBe("done");
  setUiPrivateScope("owner-b", "project-a");
  expect((await trackerStorage.load()).statuses["1.1"]).toBe("not_started");
});

const snapshot = (runId: string) => ({ workflow: { runId, status: "succeeded", startedAt: "2026-12-13T00:00:00Z",
  endedAt: "2026-12-13T00:01:00Z", activities: [] } }) as unknown as Snapshot;
function History({ snap }: { snap: Snapshot }) {
  useRunHistory(snap);
  return <div data-testid="history">{useRuns().map(run => run.runId).join(",")}</div>;
}

test("run history restores the same project and rejects a stale snapshot after a scope change", async () => {
  setRunHistoryScope("owner-a", "project-a");
  const old = snapshot("run-a");
  const view = render(<History snap={old} />);
  await waitFor(() => expect(screen.getByTestId("history").textContent).toBe("run-a"));
  act(() => setRunHistoryScope("owner-a", "project-b"));
  expect(screen.getByTestId("history").textContent).toBe("");
  view.rerender(<History snap={snapshot("run-b")} />);
  await waitFor(() => expect(screen.getByTestId("history").textContent).toBe("run-b"));
  view.unmount();
  setRunHistoryScope("owner-a", "project-a");
  render(<History snap={old} />);
  expect(screen.getByTestId("history").textContent).toBe("run-a");
});
