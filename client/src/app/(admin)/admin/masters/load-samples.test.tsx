import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { MasterBulkReport, MasterType } from "@/contracts";

import { fakeApi, renderWithRefine } from "../projects/test-harness";
import { LoadSamplesButton, samplesMessage } from "./load-samples";

afterEach(() => vi.unstubAllGlobals());

const report = (master_type: MasterType, created: number, skipped = 0): MasterBulkReport => ({
  master_type,
  mode: "upsert",
  applied: true,
  created: Array.from({ length: created }, (_, i) => `${master_type}-${i}`),
  skipped_exact: skipped,
  conflicts: [],
  errors: [],
});
const FIRST = {
  reports: [
    report("ORGANIZATION", 3),
    report("SKILLS", 8),
    report("AGENTS", 8),
    report("TOOLING", 173),
    report("RULES", 41),
  ],
};

describe("Load BuLLM samples (#1355)", () => {
  test("1355 the message says what was loaded, kept, or that nothing was new", () => {
    expect(samplesMessage(FIRST)).toBe("Loaded 233 sample rows (41 rules wait in Review).");
    expect(samplesMessage({ reports: [report("RULES", 0, 41), report("TOOLING", 0, 173)] })).toBe(
      "Nothing to add: the 214 sample rows are already here.",
    );
    expect(samplesMessage({ reports: [report("TOOLING", 2, 171)] })).toBe(
      "Loaded 2 sample rows; 171 already here were kept as they are.",
    );
  });

  test("1355 the button asks first, then POSTs once and reports the result", async () => {
    const { calls } = fakeApi({ "POST /admin/masters/samples": { body: FIRST } });
    renderWithRefine(<LoadSamplesButton />);
    fireEvent.click(screen.getByRole("button", { name: /Load BuLLM samples/ }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/Rows that already exist are kept as they are/)).toBeDefined();
    expect(calls).toHaveLength(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "Load samples" }));
    expect(
      await screen.findByText("Loaded 233 sample rows (41 rules wait in Review)."),
    ).toBeDefined();
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(1));
  });

  test("1355 a refused load shows the server's reason", async () => {
    fakeApi({
      "POST /admin/masters/samples": {
        status: 409,
        body: { status: 409, code: "VERSION_CONFLICT", title: "x", detail: "Another load won." },
      },
    });
    renderWithRefine(<LoadSamplesButton />);
    fireEvent.click(screen.getByRole("button", { name: /Load BuLLM samples/ }));
    fireEvent.click(
      within(await screen.findByRole("dialog")).getByRole("button", { name: "Load samples" }),
    );
    expect(await screen.findByText("Another load won.")).toBeDefined();
  });
});
