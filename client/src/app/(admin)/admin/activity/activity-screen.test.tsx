import { fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import {
  ACTIVITY_MAX,
  actionOf,
  activityKey,
  loadActivity,
  logChanges,
} from "@/components/admin-sheet";
import type { AuditEntry, TenantUser } from "@/contracts";

import { fakeApi, renderWithRefine } from "../projects/test-harness";

import { ActivityScreen } from "./activity-screen";
import { auditRows } from "./audit-rows";

const AT = new Date(2026, 10, 27, 14, 5);
const WAIT = { timeout: 15_000 };
const A = "t1:admin-a"; // owner = `<tenant id>:<user id>`, as useActivityOwner builds it

beforeEach(() => window.localStorage.clear());
afterEach(() => vi.restoreAllMocks());

describe("Activity: the wireframe's browser-only log (#1253)", { timeout: 30_000 }, () => {
  test("test_1253_t01_an_apply_logs_one_entry_per_change_newest_first", () => {
    logChanges(
      A,
      "System Settings",
      [{ row: "SET-05", col: "Value", oldV: "30 min", newV: "15 min" }],
      AT,
    );
    logChanges(
      A,
      "User Management",
      [{ row: "fde-A1", col: "(row)", oldV: "fde-A1", newV: "(deleted)" }],
      AT,
    );
    const log = loadActivity(A);
    expect(log.map((e) => e.values)).toEqual([
      ["27-11-2026 14:05", "User Management", "Delete", "fde-A1", "(row)", "fde-A1", "(deleted)"],
      ["27-11-2026 14:05", "System Settings", "Edit", "SET-05", "Value", "30 min", "15 min"],
    ]);
    expect(actionOf({ row: "x", col: "(row)", oldV: "", newV: "(added)" })).toBe("Add");
  });

  test("test_1253_t02_the_log_keeps_at_most_200_entries", () => {
    const many = Array.from({ length: ACTIVITY_MAX + 5 }, (_, i) => ({
      row: `R${i}`,
      col: "Value",
      oldV: "a",
      newV: "b",
    }));
    logChanges(A, "License & Payments", many, AT);
    expect(loadActivity(A)).toHaveLength(ACTIVITY_MAX);
  });

  test("test_1253_t03_storage_that_throws_or_holds_junk_breaks_nothing", () => {
    window.localStorage.setItem(activityKey(A), "{not json");
    expect(loadActivity(A)).toEqual([]);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(() =>
      logChanges(A, "System Settings", [{ row: "a", col: "b", oldV: "", newV: "c" }], AT),
    ).not.toThrow();
  });
});

// DIG-41: the screen shows the server's audit log (GET /admin/audit, this tenant only), not the browser log.
const PROJECT = "0193a5b0-0000-7000-8000-000000000001";
const ADMIN_ID = "0193a5b0-0000-7000-8000-0000000000a1";
const entry = (over: Partial<AuditEntry>): AuditEntry => ({
  id: "e1",
  action: "PROJECT_CREATED",
  entity_type: "project",
  entity_id: PROJECT,
  actor_id: ADMIN_ID,
  before: null,
  after: { name: "UI-TEST", status: "active" },
  correlation_id: "c1",
  created_at: "2026-12-14T08:30:00Z",
  ...over,
});
const CREATED = entry({});
const RENAMED = entry({
  id: "e2",
  action: "PROJECT_UPDATED",
  before: { name: "UI-TEST" },
  after: { name: "UI-TEST renamed" },
  created_at: "2026-12-14T08:31:00Z",
});
const ARCHIVED = entry({
  id: "e3",
  action: "PROJECT_ARCHIVED",
  before: { name: "UI-TEST renamed", status: "active" },
  after: { name: "UI-TEST renamed", status: "archived" },
  created_at: "2026-12-14T08:32:00Z",
});
const ADMIN = { id: ADMIN_ID, email: "admin-a@acme.com", display_name: "Admin A" } as TenantUser;
const people = { body: { items: [ADMIN], next_cursor: null } };

describe("Activity: the tenant's server audit log (DIG-41)", { timeout: 30_000 }, () => {
  test("test_dig41_t01_create_rename_archive_each_say_who_what_and_when", () => {
    const users = new Map([[ADMIN_ID, ADMIN]]);
    const rows = auditRows([ARCHIVED, RENAMED, CREATED], users).map((r) => r.values.slice(1));
    expect(rows).toEqual([
      [
        "Admin A",
        "Projects",
        "Project archived",
        "UI-TEST renamed",
        "status",
        "active",
        "archived",
      ],
      [
        "Admin A",
        "Projects",
        "Project updated",
        "UI-TEST renamed",
        "name",
        "UI-TEST",
        "UI-TEST renamed",
      ],
      ["Admin A", "Projects", "Project created", "UI-TEST", "name", "", "UI-TEST"],
      ["Admin A", "Projects", "Project created", "UI-TEST", "status", "", "active"],
    ]);
    // an unknown actor shows its id; the platform shows System; no change at all is one (row) line
    const other = auditRows([entry({ actor_id: "SYSTEM", before: null, after: null })], users);
    expect(other[0]!.values.slice(1)).toEqual([
      "System",
      "Projects",
      "Project created",
      PROJECT,
      "(row)",
      "",
      "",
    ]);
    expect(auditRows([entry({ actor_id: "x-1" })], users)[0]!.values[1]).toBe("x-1");
  });

  test("test_dig41_t02_the_grid_reads_the_server_log_and_searches_it", async () => {
    const api = fakeApi({
      "GET /admin/audit": { body: { items: [ARCHIVED, RENAMED, CREATED], next_cursor: null } },
      "GET /admin/users": people,
    });
    renderWithRefine(<ActivityScreen />);
    expect(await screen.findByText("4 of 4 events", {}, WAIT)).toBeDefined();
    expect(screen.getAllByText("Admin A").length).toBeGreaterThan(0);
    expect(screen.getByText("From the server's audit log · This organisation only")).toBeDefined();
    expect(api.calls.some((c) => c.path.startsWith("/admin/audit?limit=100"))).toBe(true);
    fireEvent.change(screen.getByLabelText("Search Activity"), { target: { value: "archived" } });
    expect(await screen.findByText("1 of 4 events")).toBeDefined();
    expect(window.localStorage.length).toBe(0); // nothing read from or kept in this browser
  });

  test("test_dig41_t03_load_older_reads_the_next_page_and_keeps_the_first", async () => {
    const api = fakeApi({
      "GET /admin/audit": [
        { body: { items: [ARCHIVED], next_cursor: "page-2" } },
        { body: { items: [RENAMED], next_cursor: null } },
      ],
      "GET /admin/users": people,
    });
    renderWithRefine(<ActivityScreen />);
    fireEvent.click(await screen.findByRole("button", { name: "Load older" }, WAIT));
    expect(await screen.findByText("2 of 2 events", {}, WAIT)).toBeDefined();
    expect(api.calls.some((c) => c.path.includes("cursor=page-2"))).toBe(true);
    expect(screen.queryByRole("button", { name: "Load older" })).toBeNull();
  });

  test("test_dig41_t04_a_refused_or_failed_read_says_so", async () => {
    fakeApi({
      "GET /admin/audit": { status: 403, body: { title: "Forbidden", detail: "No" } },
      "GET /admin/users": people,
    });
    renderWithRefine(<ActivityScreen />);
    expect(
      await screen.findByText("You can't see this organisation's activity.", {}, WAIT),
    ).toBeDefined();
    expect(screen.getByRole("button", { name: "Retry" })).toBeDefined();
  });
});
