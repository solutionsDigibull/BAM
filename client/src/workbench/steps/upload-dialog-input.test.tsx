// The upload dialog (Add files > Bulk upload / Choose folder / Upload zip) holds a real, labelled file input, so a
// person using assistive tech and a test script can choose files in it (DIG-45 follow-up: "restore the file input").
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeAll, describe, expect, test, vi } from "vitest";

import type { Snapshot } from "../api/types";

vi.mock("./RecycleBin", () => ({ RecycleBin: () => null }));
vi.mock("./OpenFile", () => ({ OpenFileButton: () => null }));
vi.mock("./UploadIdle", () => ({ UploadIdle: () => null }));

import { skipGoal } from "../lib/goal";
import { setPickHandler, UploadFilesBlock } from "./UploadPanes";

const snap = { uploads: [], scanEvents: [], steps: [{ editable: true }], persist: {}, sowGeneration: [] } as unknown as Snapshot;
const file = (name: string) => new File([new Uint8Array(4)], name);

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function showModal() { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close = function close() { this.removeAttribute("open"); };
  globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as never;
  skipGoal(); // files can be added once the goal is approved
});
afterEach(() => { cleanup(); setPickHandler(null); });

function openDialog(option: RegExp) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <UploadFilesBlock snap={snap} />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: /Add files/ }));
  fireEvent.click(screen.getByRole("menuitem", { name: option }));
  return screen.getByRole("dialog");
}

describe("The upload dialog has a real file input", () => {
  test("test_upload_input_t01_bulk_upload_takes_files_from_its_labelled_input", () => {
    const handler = vi.fn();
    setPickHandler(handler);
    const dialog = openDialog(/Bulk upload/);
    const input = within(dialog).getByLabelText(/Choose files/) as HTMLInputElement;
    expect(input.type).toBe("file");
    expect(input.multiple).toBe(true);
    expect(input.accept).toContain(".pdf");
    fireEvent.change(input, { target: { files: [file("a.pdf"), file("b.xlsx")] } });
    expect(handler).toHaveBeenCalledTimes(1);
    expect(handler.mock.calls[0]![0].map((f: File) => f.name)).toEqual(["a.pdf", "b.xlsx"]);
    expect(handler.mock.calls[0]![1]).toBe("files");
  });

  test("test_upload_input_t02_browse_opens_the_same_input", () => {
    const dialog = openDialog(/Bulk upload/);
    const input = within(dialog).getByLabelText(/Choose files/) as HTMLInputElement;
    const click = vi.spyOn(input, "click");
    fireEvent.click(within(dialog).getByRole("button", { name: "Browse files" }));
    expect(click).toHaveBeenCalledTimes(1);
  });

  test("test_upload_input_t03_zip_takes_one_archive_and_folder_picks_a_directory", () => {
    const zip = within(openDialog(/Upload zip/)).getByLabelText(/Choose a ZIP archive/) as HTMLInputElement;
    expect(zip.multiple).toBe(false);
    expect(zip.accept).toBe(".zip");
    cleanup();
    const folder = within(openDialog(/Choose folder/)).getByLabelText(/Choose a folder/) as HTMLInputElement;
    expect(folder.hasAttribute("webkitdirectory")).toBe(true);
  });

  test("test_upload_input_t04_cancelling_the_picker_changes_nothing", () => {
    const handler = vi.fn();
    setPickHandler(handler);
    const dialog = openDialog(/Bulk upload/);
    fireEvent.change(within(dialog).getByLabelText(/Choose files/), { target: { files: [] } });
    expect(handler).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeDefined(); // still open
  });
});
