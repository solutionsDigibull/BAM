import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { SettingRow, SystemSettingsView } from "@/contracts";

import { fakeApi, renderWithRefine } from "../projects/test-harness";

import { SettingsScreen } from "./settings-screen";

const ROWS: SettingRow[] = [
  {
    id: "seed-set-01",
    setting_id: "SET-01",
    setting: "Instance name",
    value: "BuLLM",
    scope: "Tenant",
    owner: "Admin",
    updated: "28-10-2026",
    status: "Active",
  },
  {
    id: "seed-set-05",
    setting_id: "SET-05",
    setting: "Session timeout",
    value: "30 min",
    scope: "Security",
    owner: "Admin",
    updated: "28-10-2026",
    status: "Active",
  },
  {
    id: "seed-set-08",
    setting_id: "SET-08",
    setting: "Maintenance mode",
    value: "Off",
    scope: "Tenant",
    owner: "Admin",
    updated: "28-10-2026",
    status: "Off",
  },
];
const view = (rows: SettingRow[], is_default: boolean): SystemSettingsView => ({
  rows,
  is_default,
});
const GET = "GET /admin/settings";
const PUT = "PUT /admin/settings";

afterEach(() => vi.unstubAllGlobals());

describe("Admin · System Settings (#1235)", { timeout: 30_000 }, () => {
  test("test_1235_t06_the_table_shows_the_tenants_rows_and_searches_them", async () => {
    fakeApi({ [GET]: { body: view(ROWS, true), etag: '"0"' } });
    renderWithRefine(<SettingsScreen />);
    expect(await screen.findByText("Session timeout", {}, { timeout: 15_000 })).toBeDefined();
    expect(screen.getByText("3 of 3 settings")).toBeDefined();
    expect(screen.getByText("Hover a header for its description.")).toBeDefined();
    fireEvent.change(screen.getByLabelText("Search System Settings"), {
      target: { value: "maintenance" },
    });
    expect(await screen.findByText("1 of 3 settings")).toBeDefined();
  });

  test("test_1235_t06_delete_a_row_then_apply_saves_every_row_with_if_match", async () => {
    const saved = view(ROWS.slice(0, 2), false);
    const { calls } = fakeApi({
      [GET]: [
        { body: view(ROWS, true), etag: '"0"' },
        { body: saved, etag: '"1"' },
      ],
      [PUT]: { body: saved, etag: '"1"' },
    });
    const { container } = renderWithRefine(<SettingsScreen />);
    await screen.findByText("Maintenance mode", {}, { timeout: 15_000 });
    const row = await waitFor(() => {
      const el = container.querySelector('.ag-row[row-id="seed-set-08"]');
      if (!el) throw new Error("row not rendered yet");
      return el;
    });
    fireEvent.contextMenu(row);
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete row" }));
    expect(await screen.findByText("1 unsaved change in System Settings")).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("(deleted)")).toBeDefined();
    fireEvent.click(within(dialog).getByRole("button", { name: "Apply changes" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const put = calls.find((c) => c.method === "PUT")!;
    expect(new Headers(put.init.headers).get("if-match")).toBe('"0"');
    const body = JSON.parse(String(put.init.body)) as { rows: SettingRow[] };
    expect(body.rows.map((r) => r.id)).toEqual(["seed-set-01", "seed-set-05"]);
  });

  test("test_1235_t06_discard_drops_pending_changes", async () => {
    fakeApi({ [GET]: { body: view(ROWS, true), etag: '"0"' } });
    const { container } = renderWithRefine(<SettingsScreen />);
    await screen.findByText("Instance name", {}, { timeout: 15_000 });
    const row = await waitFor(() => {
      const el = container.querySelector('.ag-row[row-id="seed-set-01"]');
      if (!el) throw new Error("row not rendered yet");
      return el;
    });
    fireEvent.contextMenu(row);
    fireEvent.click(await screen.findByRole("menuitem", { name: "Add row" }));
    expect(await screen.findByText("1 unsaved change in System Settings")).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Discard" }));
    await waitFor(() => expect(screen.queryByText(/unsaved change/)).toBeNull());
    expect(screen.getByText("3 of 3 settings")).toBeDefined();
  });
});
