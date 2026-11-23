import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { RetryConflict, type Snapshot, type UploadRecord } from "../api/types";

const retryScan = vi.hoisted(() => vi.fn());
vi.mock("../api/adapter", () => ({ api: { retryScan } }));
vi.mock("./RecycleBin", () => ({ RecycleBin: () => null }));
vi.mock("./OpenFile", () => ({ OpenFileButton: () => null }));
vi.mock("./UploadIdle", () => ({ UploadIdle: () => null }));

import { setUi } from "../lib/store";
import { UploadResults } from "./UploadPanes";

// A document whose check did not finish: the snapshot offers Retry.
const failedDoc = (): UploadRecord =>
  ({ id: "d1", name: "rfq.pdf", size: 1024, status: "stored", scan: "scanning", scanError: "scanner unavailable", uploadedAt: "2026-11-09T10:00:00Z", objectKey: "", parts: 1, batchId: "p" }) as UploadRecord;
const snapOf = (uploads: UploadRecord[]) => ({ uploads, steps: [{ editable: true }], persist: {}, sowGeneration: [] }) as unknown as Snapshot;
const wrap = (s: Snapshot, qc: QueryClient) => <QueryClientProvider client={qc}><UploadResults snap={s} /></QueryClientProvider>;

beforeEach(() => { retryScan.mockReset(); setUi({ retryNotes: {} }); vi.spyOn(console, "error").mockImplementation(() => {}); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("Upload retry on a file that already recovered", () => {
  test("a 409 shows 'This file already recovered.' on the file, refreshes the snapshot, and is not console-only", async () => {
    retryScan.mockRejectedValue(new RetryConflict("Only failed documents can be retried"));
    const qc = new QueryClient();
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    const { rerender } = render(wrap(snapOf([failedDoc()]), qc));
    fireEvent.click(screen.getByRole("button", { name: /Retry/ }));
    expect((await screen.findByText("This file already recovered.")).closest("[role=status]")).toBeTruthy();
    expect(invalidate).toHaveBeenCalled();
    expect(console.error).not.toHaveBeenCalled(); // handled, not a stuck/swallowed error
    // The refreshed snapshot has the recovered document: no Retry left, the note stays on its row.
    await act(async () => { rerender(wrap(snapOf([{ ...failedDoc(), scanError: undefined, scan: "verified", released: true } as UploadRecord]), qc)); });
    expect(screen.queryByRole("button", { name: /Retry/ })).toBeNull();
    expect(screen.getByText("This file already recovered.")).toBeTruthy();
  });

  test("a genuine retry still calls the backend and shows no 'recovered' note", async () => {
    retryScan.mockResolvedValue(undefined);
    render(wrap(snapOf([failedDoc()]), new QueryClient()));
    fireEvent.click(screen.getByRole("button", { name: /Retry/ }));
    await waitFor(() => expect(retryScan).toHaveBeenCalledWith("d1"));
    expect(screen.queryByText("This file already recovered.")).toBeNull();
  });

  test("other errors are not turned into the 'recovered' note", async () => {
    retryScan.mockRejectedValue(new Error("Scanner is down"));
    render(wrap(snapOf([failedDoc()]), new QueryClient()));
    fireEvent.click(screen.getByRole("button", { name: /Retry/ }));
    await waitFor(() => expect(retryScan).toHaveBeenCalled());
    await waitFor(() => expect(console.error).toHaveBeenCalled());
    expect(screen.queryByText("This file already recovered.")).toBeNull();
  });
});
