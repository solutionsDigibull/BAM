// #1198 (BUG-07): a file refused because the project already has 20 files shows one card with the reason, not
// "Upload interrupted" plus "Replace it with a readable copy".
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { Snapshot } from "../api/types";

const uploadFile = vi.hoisted(() => vi.fn());
vi.mock("../api/adapter", () => ({ api: { uploadFile } }));
vi.mock("../lib/goal", async (importOriginal) => ({ ...(await importOriginal<typeof import("../lib/goal")>()), addFilesLocked: () => false }));
vi.mock("./RecycleBin", () => ({ RecycleBin: () => null }));
vi.mock("./OpenFile", () => ({ OpenFileButton: () => null }));
vi.mock("./UploadIdle", () => ({ UploadIdle: () => null }));

import { UploadRefused } from "../http/upload";
import { setUi, uploadFiles, uppy } from "../lib/store";
import { UploadResults } from "./UploadPanes";

const snap = { uploads: [], steps: [{ editable: true }], persist: {}, sowGeneration: [] } as unknown as Snapshot;

afterEach(() => { cleanup(); uppy.clear(); setUi({ rejected: [] }); });

describe("#1198 a full project", () => {
  test("test_1198_t04_one_card_says_the_project_is_full_with_no_retry", async () => {
    uploadFile.mockRejectedValue(new UploadRefused("This project already has 20 files"));
    render(<QueryClientProvider client={new QueryClient()}><UploadResults snap={snap} /></QueryClientProvider>);
    uploadFiles([new File(["# one more"], "extra.md", { type: "text/markdown" })]);
    await waitFor(() => expect(uploadFile).toHaveBeenCalled());
    expect(await screen.findByText("Project is full.")).toBeTruthy();
    expect(screen.getByText("This project already has 20 files. Remove one to add another.")).toBeTruthy();
    await waitFor(() => expect(screen.getAllByText("extra.md")).toHaveLength(1)); // one card, not two
    expect(screen.queryByText(/Upload interrupted/)).toBeNull();
    expect(screen.queryByText(/readable copy/)).toBeNull();
    expect(screen.queryByRole("button", { name: /Retry/ })).toBeNull();
    expect(uppy.getFiles()).toHaveLength(0); // it left the uploader: nothing to resume
  });
});
