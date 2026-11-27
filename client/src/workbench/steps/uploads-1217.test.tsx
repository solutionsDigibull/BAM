// #1217 (follow-up to BUG-10, FT-40b): files from Choose folder keep their folder path, so same-name files from
// different folders can be told apart, like zip members (#1194). A single file still shows only its name.
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { DocumentOut } from "@/contracts";
import type { Snapshot } from "../api/types";

const uploadFile = vi.hoisted(() => vi.fn());
vi.mock("../api/adapter", () => ({ api: { uploadFile } }));
vi.mock("../lib/goal", async (importOriginal) => ({ ...(await importOriginal<typeof import("../lib/goal")>()), addFilesLocked: () => false }));
vi.mock("./RecycleBin", () => ({ RecycleBin: () => null }));
vi.mock("./OpenFile", () => ({ OpenFileButton: () => null }));
vi.mock("./UploadIdle", () => ({ UploadIdle: () => null }));

import { toUploadRecord } from "../http/documents";
import { setUi, uploadFiles, uppy } from "../lib/store";
import { UploadResults } from "./UploadPanes";

const NAME = "01-process-description.md";
/** A file as Choose folder gives it: `webkitRelativePath` is set by the browser. */
const fromFolder = (path: string, body = "# x") => {
  const f = new File([body], NAME, { type: "text/markdown", lastModified: 1_700_000_000_000 });
  Object.defineProperty(f, "webkitRelativePath", { value: path });
  return f;
};
const doc = (id: string, archive_path?: string, title = NAME): DocumentOut => ({
  id, title, state: "PARSED", size: 100, mime: "text/markdown", sha256: "x", created_at: "2026-11-27T10:00:00Z", archive_path,
});
const show = (docs: DocumentOut[]) => {
  const snap = { uploads: docs.map(toUploadRecord), steps: [{ editable: true }], persist: {}, sowGeneration: [] } as unknown as Snapshot;
  return render(<QueryClientProvider client={new QueryClient()}><UploadResults snap={snap} /></QueryClientProvider>);
};

afterEach(() => { cleanup(); uppy.clear(); setUi({ rejected: [] }); uploadFile.mockReset(); });

describe("#1217 folder uploads keep their folder path", () => {
  test("test_1217_t06_choose_folder_files_are_sent_with_their_relative_path", async () => {
    uploadFile.mockImplementation(() => new Promise(() => {})); // stays in flight: only the call matters
    // Same name, size and lastModified: only the folder tells them apart (Uppy would otherwise drop one as a duplicate).
    uploadFiles([fromFolder(`project/marketing/${NAME}`), fromFolder(`project/pfmea/${NAME}`, "# y")]);
    await waitFor(() => expect(uploadFile).toHaveBeenCalledTimes(2));
    const paths = uploadFile.mock.calls.map(c => (c[0] as { path?: string }).path).sort();
    expect(paths).toEqual([`project/marketing/${NAME}`, `project/pfmea/${NAME}`]);
  });

  test("test_1217_t06_a_single_file_is_sent_without_a_path", async () => {
    uploadFile.mockImplementation(() => new Promise(() => {}));
    uploadFiles([new File(["# z"], "rfq.md", { type: "text/markdown" })]);
    await waitFor(() => expect(uploadFile).toHaveBeenCalledTimes(1));
    expect((uploadFile.mock.calls[0]![0] as { path?: string }).path).toBeUndefined();
  });

  test("test_1217_t07_folder_rows_show_their_folder_path_and_a_single_file_its_name", () => {
    show([doc("a", `project/marketing/${NAME}`), doc("b", `project/pfmea/${NAME}`), doc("c", undefined, "rfq.pdf")]);
    const heads = screen.getAllByRole("rowheader").map(h => h.textContent);
    expect(heads).toEqual([`project/marketing/${NAME}`, `project/pfmea/${NAME}`, "rfq.pdf"]);
  });
});
