// #1190 (tester BUG-03, FT-40): a Markdown file (from a zip or not) is a Document in the Documents lane, only real
// archives are typed "Archive", and each uploaded row shows its scan state (Scanning, then Verified).
import { cleanup, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { Snapshot, UploadRecord } from "../api/types";

vi.mock("../api/adapter", () => ({ api: {} }));
vi.mock("./RecycleBin", () => ({ RecycleBin: () => null }));
vi.mock("./OpenFile", () => ({ OpenFileButton: () => null }));
vi.mock("./UploadIdle", () => ({ UploadIdle: () => null }));

import { detectKind } from "../api/fileKind";
import { UploadResults } from "./UploadPanes";

const doc = (id: string, name: string, done: boolean): UploadRecord =>
  ({ id, name, size: 1024, status: "stored", scan: done ? "verified" : "scanning", released: done, uploadedAt: "2026-11-26T10:00:00Z", objectKey: "", parts: 1, batchId: "p" }) as UploadRecord;
const snapOf = (uploads: UploadRecord[]) => ({ uploads, steps: [{ editable: true }], persist: {}, sowGeneration: [] }) as unknown as Snapshot;
const show = (uploads: UploadRecord[]) =>
  render(<QueryClientProvider client={new QueryClient()}><UploadResults snap={snapOf(uploads)} /></QueryClientProvider>);
const rowOf = (name: string) => screen.getByRole("rowheader", { name: new RegExp(name.replace(".", "\.")) }).closest("tr")!;

afterEach(cleanup);

describe("#1190 zipped .md files: type, lane and scan state", () => {
  test("test_1190_t01_md_is_a_document_in_the_documents_lane", () => {
    expect(detectKind("01-process-description.md")).toEqual({ type: "Document", lane: "Documents" });
    expect(detectKind("README.MD").lane).toBe("Documents");
  });

  test("test_1190_t02_only_real_archives_are_typed_archive", () => {
    expect(detectKind("sbam-test-data_1.zip").type).toBe("Archive");
    expect(detectKind("bundle.tar.gz").type).toBe("Archive");
    expect(detectKind("config.json").type).not.toBe("Archive");
    expect(detectKind("notes.md").type).not.toBe("Archive");
  });

  test("test_1190_t03_rows_show_scanning_then_verified", () => {
    const { rerender } = show([doc("a", "01-process-description.md", false)]);
    expect(within(rowOf("01-process-description.md")).getByText("Scanning")).toBeTruthy();
    expect(within(rowOf("01-process-description.md")).queryByText("Verified")).toBeNull();
    rerender(<QueryClientProvider client={new QueryClient()}><UploadResults snap={snapOf([doc("a", "01-process-description.md", true)])} /></QueryClientProvider>);
    expect(within(rowOf("01-process-description.md")).getByText("Verified")).toBeTruthy();
    expect(within(rowOf("01-process-description.md")).queryByText("Scanning")).toBeNull();
    expect(within(rowOf("01-process-description.md")).queryByText("Archive")).toBeNull();
  });

  test("test_1190_t04_source_lanes_count_md_files_as_documents", () => {
    show([doc("z", "sbam-test-data_1.zip", true), doc("a", "01-process-description.md", true), doc("b", "02-roles.md", true)]);
    const lanes = screen.getByRole("heading", { name: "Source lanes" }).closest("section")!;
    const count = (lane: string) => within(lanes).getByText(lane).previousElementSibling?.textContent;
    expect(count("Documents")).toBe("2");
    expect(count("Other")).toBe("1");
  });
});
