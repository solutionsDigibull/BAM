import { fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import {
  ACTIVITY_MAX,
  actionOf,
  activityKey,
  loadActivity,
  logChanges,
} from "@/components/admin-sheet";
import type { Me } from "@/contracts";

import { fakeApi, renderWithRefine } from "../projects/test-harness";

import { ActivityScreen } from "./activity-screen";

const AT = new Date(2026, 10, 27, 14, 5);
const WAIT = { timeout: 15_000 };
const ME = (tenant: string, user: string): Me => ({
  user: { id: user, email: `${user}@acme.com`, display_name: user } as Me["user"],
  tenant: { id: tenant, name: "Acme", keycloak_org_id: null } as Me["tenant"],
  roles: ["sbam-admin"],
  assigned_projects: [],
});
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

  test("test_1253_t04_the_read_only_grid_shows_the_log_and_searches_it", async () => {
    logChanges(
      A,
      "System Settings",
      [{ row: "SET-05", col: "Value", oldV: "30 min", newV: "15 min" }],
      AT,
    );
    logChanges(
      A,
      "User Management",
      [{ row: "fde-A1", col: "Role", oldV: "FDE", newV: "Admin" }],
      AT,
    );
    fakeApi({ "GET /me": { body: ME("t1", "admin-a") } });
    renderWithRefine(<ActivityScreen />);
    expect(await screen.findByText("fde-A1", {}, WAIT)).toBeDefined();
    expect(screen.getByText("2 of 2 events")).toBeDefined();
    expect(screen.getByText("Saved in this browser only · No backend connected")).toBeDefined();
    fireEvent.change(screen.getByLabelText("Search Activity"), { target: { value: "settings" } });
    expect(await screen.findByText("1 of 2 events")).toBeDefined();
  });

  test("test_1253_t05_another_admin_or_tenant_on_this_browser_never_sees_the_log", async () => {
    logChanges(
      A,
      "User Management",
      [{ row: "fde-A1", col: "Role", oldV: "FDE", newV: "Admin" }],
      AT,
    );
    expect(loadActivity("t1:admin-b")).toEqual([]); // same tenant, other admin
    expect(loadActivity("t2:admin-a")).toEqual([]); // same user id, other tenant
    expect(loadActivity(undefined)).toEqual([]); // /me not answered yet: nothing read
    logChanges(undefined, "System Settings", [{ row: "a", col: "b", oldV: "", newV: "c" }], AT);
    expect(window.localStorage.length).toBe(1); // nothing kept without an owner
    fakeApi({ "GET /me": { body: ME("t1", "admin-b") } });
    renderWithRefine(<ActivityScreen />);
    expect(await screen.findByText("0 of 0 events", {}, WAIT)).toBeDefined();
    expect(screen.queryByText("fde-A1")).toBeNull();
  });
});
