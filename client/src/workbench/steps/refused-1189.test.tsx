// #1186 (BUG-04) and #1189 (BUG-08): refused files at selection. System files are filtered out silently and never
// listed; a cancelled selection leaves nothing under Needs attention; one drop is one selection; no file is listed twice.
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeAll, beforeEach, describe, expect, test, vi } from "vitest";

import type { Snapshot } from "../api/types";

vi.mock("@uppy/react/dashboard", () => ({ default: () => null }));
vi.mock("../rag/RagScreens", () => ({ PipelineCard: () => null }));
vi.mock("./RecycleBin", () => ({ RecycleBin: () => null }));
vi.mock("./OpenFile", () => ({ OpenFileButton: () => null }));
vi.mock("./UploadIdle", () => ({ UploadIdle: () => null }));
vi.mock("./UploadPanes", async (orig) => ({ ...(await orig<typeof import("./UploadPanes")>()), UploadResults: () => null }));
const uploadFiles = vi.hoisted(() => vi.fn());
vi.mock("../lib/store", async (orig) => ({ ...(await orig<typeof import("../lib/store")>()), uploadFiles }));

import { getUi, setUi } from "../lib/store";
import { skipGoal } from "../lib/goal";
import { pickFiles, setPickHandler, UploadFilesBlock } from "./UploadPanes";
import { Intake } from "./Intake";

const snap = { uploads: [], scanEvents: [], steps: [{ editable: true }], persist: {}, sowGeneration: [] } as unknown as Snapshot;
const info = { editable: true } as never;
const file = (name: string, size = 10) => new File([new Uint8Array(size)], name);
const names = () => getUi().rejected.map((r) => r.name);

function renderIntake() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <Intake snap={snap} info={info} view="upload" />
    </QueryClientProvider>,
  );
}
const pick = (files: File[]) => act(() => pickFiles(files, "drop"));

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function showModal() { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close = function close() { this.removeAttribute("open"); };
  globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as never;
  skipGoal(); // files can be added once the goal is approved
});
beforeEach(() => { setUi({ rejected: [] }); uploadFiles.mockReset(); });
afterEach(() => { cleanup(); setPickHandler(null); });

describe("System files are never listed as failed (#1186, BUG-04)", () => {
  test("test_1186_t01_system_files_never_reach_the_refused_list", () => {
    renderIntake();
    pick([file(".DS_Store", 0), file("Thumbs.db"), file("a.pdf")]);
    expect(screen.getAllByText("Filtered out - system file")).toHaveLength(2); // still shown in the review dialog
    fireEvent.click(screen.getByRole("button", { name: /Upload 1 file/ }));
    expect(uploadFiles).toHaveBeenCalledTimes(1);
    expect(getUi().rejected).toEqual([]);
  });

  test("test_1186_t02_only_the_unsupported_file_is_listed_not_the_system_files", () => {
    renderIntake();
    pick([file(".DS_Store"), file("Thumbs.db"), file("tool.exe"), file("a.pdf")]);
    fireEvent.click(screen.getByRole("button", { name: /Upload 1 file/ }));
    expect(getUi().rejected.map((r) => [r.name, r.reason])).toEqual([["tool.exe", "Unsupported type (.exe)"]]);
  });
});

describe("Cancelled selections leave no trace (#1189, BUG-08)", () => {
  test("test_1189_t01_cancel_leaves_nothing_under_needs_attention", () => {
    renderIntake();
    pick([file("tool.exe"), file("empty.pdf", 0), file(".DS_Store"), file("Thumbs.db")]);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(getUi().rejected).toEqual([]);
    pick([file("tool.exe"), file("empty.pdf", 0)]); // a second cancelled attempt does not grow anything
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(getUi().rejected).toEqual([]);
  });

  test("test_1189_t02_one_drop_on_the_upload_modal_is_one_selection", () => {
    const handler = vi.fn();
    setPickHandler(handler);
    render(
      <QueryClientProvider client={new QueryClient()}>
        <UploadFilesBlock snap={snap} />
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: /Add files/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: /Bulk upload/ }));
    fireEvent.drop(screen.getByRole("button", { name: "Drag and drop files here, or browse" }), { dataTransfer: { files: [file("tool.exe")] } });
    expect(handler).toHaveBeenCalledTimes(1);
  });

  test("test_1189_t03_a_refused_file_is_listed_once_across_attempts", () => {
    renderIntake();
    for (let i = 0; i < 2; i++) {
      pick([file("tool.exe"), file("a.pdf")]);
      fireEvent.click(screen.getByRole("button", { name: /Upload 1 file/ }));
    }
    expect(names()).toEqual(["tool.exe"]);
  });
});
