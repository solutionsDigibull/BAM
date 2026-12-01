import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { LicenseRow, LicensesView } from "@/contracts";

import { fakeApi, renderWithRefine } from "../projects/test-harness";

import { COLUMNS, changes } from "./licenses-api";
import { LicensesScreen } from "./licenses-screen";

const row = (n: number, plan: string, status: string): LicenseRow => ({
  id: `seed-lic-0${n}`,
  license_id: `LIC-0${n}`,
  plan,
  seats: "5",
  renewal: "01-12-2026",
  amount: "$125 / month",
  billing_contact: "finance@digibull.ai",
  status,
});
const ROWS = [
  row(1, "Anthropic Team", "Paid"),
  row(2, "OpenAI Business", "Paid"),
  row(3, "GitHub Team", "Current"),
];
const view = (rows: LicenseRow[], is_default: boolean): LicensesView => ({ rows, is_default });
const GET = "GET /admin/licenses";
const PUT = "PUT /admin/licenses";
const WAIT = { timeout: 15_000 };

afterEach(() => vi.unstubAllGlobals());

async function gridRow(container: HTMLElement, id: string) {
  return waitFor(() => {
    const el = container.querySelector(`.ag-row[row-id="${id}"]`);
    if (!el) throw new Error("row not rendered yet");
    return el as HTMLElement;
  }, WAIT);
}

describe("License & Payments (#1246)", { timeout: 30_000 }, () => {
  test("test_1246_t06_the_seven_wireframe_columns_and_their_changes", () => {
    expect(COLUMNS.map((c) => c.header)).toEqual([
      "License ID",
      "Plan",
      "Seats",
      "Renewal",
      "Amount",
      "Billing contact",
      "Status",
    ]);
    expect(changes(ROWS, [{ ...ROWS[0]!, seats: "8" }])).toEqual([
      { row: "LIC-01", col: "Seats", oldV: "5", newV: "8" },
      { row: "LIC-02", col: "(row)", oldV: "LIC-02", newV: "(deleted)" },
      { row: "LIC-03", col: "(row)", oldV: "LIC-03", newV: "(deleted)" },
    ]);
  });

  test("test_1246_t06_the_table_shows_the_rows_and_searches_them", async () => {
    fakeApi({ [GET]: { body: view(ROWS, true), etag: '"0"' } });
    renderWithRefine(<LicensesScreen />);
    expect(await screen.findByText("GitHub Team", {}, WAIT)).toBeDefined();
    expect(screen.getByText("3 of 3 records")).toBeDefined();
    fireEvent.change(screen.getByLabelText("Search License & Payments"), {
      target: { value: "github" },
    });
    expect(await screen.findByText("1 of 3 records")).toBeDefined();
  });

  test("test_1246_t06_delete_a_row_then_apply_saves_every_row_with_if_match", async () => {
    const saved = view(ROWS.slice(0, 2), false);
    const { calls } = fakeApi({
      [GET]: [
        { body: view(ROWS, true), etag: '"0"' },
        { body: saved, etag: '"1"' },
      ],
      [PUT]: { body: saved, etag: '"1"' },
    });
    const { container } = renderWithRefine(<LicensesScreen />);
    fireEvent.contextMenu(await gridRow(container, "seed-lic-03"));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete row" }));
    expect(await screen.findByText("1 unsaved change in License & Payments")).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Apply changes" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const put = calls.find((c) => c.method === "PUT")!;
    expect(new Headers(put.init.headers).get("if-match")).toBe('"0"');
    expect(
      (JSON.parse(String(put.init.body)) as { rows: LicenseRow[] }).rows.map((r) => r.id),
    ).toEqual(["seed-lic-01", "seed-lic-02"]);
  });
});
