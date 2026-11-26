// #1188 (BUG-05): when nothing in a selection can be uploaded, the review dialog names the real reasons with correct
// grammar, and the "convert … save as PDF" hint shows only when a file type was refused.
import { act, cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeAll, describe, expect, test, vi } from "vitest";

import type { Snapshot } from "../api/types";

vi.mock("@uppy/react/dashboard", () => ({ default: () => null }));
vi.mock("../rag/RagScreens", () => ({ PipelineCard: () => null }));
vi.mock("./RecycleBin", () => ({ RecycleBin: () => null }));
vi.mock("./OpenFile", () => ({ OpenFileButton: () => null }));
vi.mock("./UploadIdle", () => ({ UploadIdle: () => null }));
vi.mock("./UploadPanes", async (orig) => ({ ...(await orig<typeof import("./UploadPanes")>()), UploadResults: () => null }));

import { skipGoal } from "../lib/goal";
import { pickFiles, setPickHandler } from "./UploadPanes";
import { Intake } from "./Intake";

const snap = { uploads: [], scanEvents: [], steps: [{ editable: true }], persist: {}, sowGeneration: [] } as unknown as Snapshot;
const file = (name: string, size = 10) => new File([new Uint8Array(size)], name);
const MB16 = 16 * 1024 * 1024;

/** Picks the files and returns the review dialog's lead and hint text. */
function review(files: File[]) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Intake snap={snap} info={{ editable: true } as never} view="upload" />
    </QueryClientProvider>,
  );
  act(() => pickFiles(files, "drop"));
  const dialog = screen.getByRole("dialog", { name: "Review your selection" });
  return { lead: dialog.querySelector(".review-lead")!.textContent!, hint: dialog.querySelector(".sel-hint")?.textContent ?? "" };
}

beforeAll(() => {
  HTMLDialogElement.prototype.showModal = function showModal() { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close = function close() { this.removeAttribute("open"); };
  skipGoal(); // files can be added once the goal is approved
});
afterEach(() => { cleanup(); setPickHandler(null); });

describe("Rejection summary names the real reason (#1188, BUG-05)", () => {
  test("test_1188_t01_one_empty_file_says_it_is_empty", () => {
    const { lead, hint } = review([file("empty.pdf", 0)]);
    expect(lead).toBe("The file can't be uploaded: it is empty.");
    expect(lead).not.toMatch(/None of the 1 file|Accepted types/);
    expect(hint).not.toMatch(/Convert|save as PDF/);
  });

  test("test_1188_t02_one_16mb_pdf_names_the_size_limit", () => {
    const { lead, hint } = review([file("big.pdf", MB16)]);
    expect(lead).toBe("The file can't be uploaded: it is over 15 MB.");
    expect(hint).not.toMatch(/Convert|save as PDF/);
  });

  test("test_1188_t03_one_unsupported_file_names_its_type_and_the_accepted_types", () => {
    const { lead } = review([file("tool.exe")]);
    expect(lead).toMatch(/^The file can't be uploaded: it has an unsupported type \(\.exe\)\. Accepted types: .*PDF/);
  });

  test("test_1188_t04_mixed_reasons_are_each_counted_with_plural_grammar", () => {
    const { lead } = review([file("tool.exe"), file("a.pdf", 0), file("b.pdf", 0), file("big.pdf", MB16)]);
    expect(lead).toMatch(/^None of the 4 files can be uploaded: 1 has an unsupported type \(\.exe\), 2 are empty, 1 is over 15 MB\. Accepted types: /);
  });

  test("test_1188_t05_convert_hint_only_when_a_type_was_refused", () => {
    expect(review([file("a.pdf", 0), file("big.pdf", MB16)]).hint).toBe("Failed files are never uploaded.");
    cleanup();
    expect(review([file("tool.exe"), file("a.pdf", 0)]).hint).toMatch(/Convert documents you need to .* \(for example, save as PDF\)/);
  });
});
