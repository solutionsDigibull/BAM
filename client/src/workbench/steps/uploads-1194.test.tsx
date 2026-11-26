// #1194 (tester BUG-10, FT-40b): files with the same name from different folders of a zip show their folder path,
// from the member path the server keeps (`DocumentOut.archive_path`).
import { cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { DocumentOut } from "@/contracts";
import type { Snapshot } from "../api/types";

vi.mock("../api/adapter", () => ({ api: {} }));
vi.mock("./RecycleBin", () => ({ RecycleBin: () => null }));
vi.mock("./OpenFile", () => ({ OpenFileButton: () => null }));
vi.mock("./UploadIdle", () => ({ UploadIdle: () => null }));

import { toUploadRecord } from "../http/documents";
import { UploadResults } from "./UploadPanes";

const doc = (id: string, title: string, archive_path?: string): DocumentOut => ({
  id, title, state: "PARSED", size: 100, mime: "text/markdown", sha256: "x", created_at: "2026-11-26T10:00:00Z", archive_path,
});
const show = (docs: DocumentOut[]) => {
  const snap = { uploads: docs.map(toUploadRecord), steps: [{ editable: true }], persist: {}, sowGeneration: [] } as unknown as Snapshot;
  return render(<QueryClientProvider client={new QueryClient()}><UploadResults snap={snap} /></QueryClientProvider>);
};

afterEach(cleanup);

describe("#1194 archive members show their folder path", () => {
  test("test_1194_t01_upload_record_keeps_the_archive_path", () => {
    expect(toUploadRecord(doc("a", "01-process-description.md", "marketing/01-process-description.md")).path).toBe("marketing/01-process-description.md");
    expect(toUploadRecord(doc("b", "spec.pdf")).path).toBeUndefined();
  });

  test("test_1194_t02_same_name_members_from_different_folders_differ", () => {
    show([doc("a", "01-process-description.md", "marketing/01-process-description.md"), doc("b", "01-process-description.md", "pfmea/01-process-description.md")]);
    const heads = screen.getAllByRole("rowheader").map(h => h.textContent);
    expect(heads).toEqual(["marketing/01-process-description.md", "pfmea/01-process-description.md"]);
    expect(screen.getByRole("rowheader", { name: "pfmea/01-process-description.md" }).getAttribute("title")).toBe("pfmea/01-process-description.md");
  });

  test("test_1194_t03_a_direct_upload_still_shows_just_its_name", () => {
    show([doc("c", "rfq.pdf")]);
    const head = screen.getByRole("rowheader");
    expect(head.textContent).toBe("rfq.pdf");
    expect(head.getAttribute("title")).toBe("rfq.pdf");
  });
});
