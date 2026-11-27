import { describe, expect, test } from "vitest";

import { user } from "../projects/test-harness";

import {
  COLUMNS,
  cells,
  changes,
  patchOf,
  refusal,
  rolesOf,
  roleText,
  statusOptions,
} from "./users-sheet";

const ADMIN = user("0190f3a2-7b1c-7d4e-8f00-0000000000a1", "admin-A", ["sbam-admin"]);
const FDE = user("0190f3a2-7b1c-7d4e-8f00-0000000000f1", "fde-A1");

describe("User Management grid logic (#1237)", () => {
  test("test_1237_t01_wireframe_columns_each_with_a_field_guide", () => {
    expect(COLUMNS.map((c) => c.header)).toEqual([
      "User ID",
      "Name",
      "Email",
      "Role",
      "Workspace",
      "Last active",
      "Status",
    ]);
    expect(COLUMNS.every((c) => c.description)).toBe(true);
    expect(cells(FDE, "Acme")).toMatchObject({
      role: "FDE",
      workspace: "Acme",
      last: "Never",
      status: "Active",
    });
  });

  test("test_1237_t03_roles_text_round_trips", () => {
    expect(rolesOf("Admin, FDE")).toEqual(["sbam-admin", "sbam-fde"]);
    expect(roleText(["sbam-fde", "sbam-admin"])).toBe("Admin, FDE");
    expect(statusOptions({ ...FDE, status: "DEACTIVATED" })).toEqual(["Deactivated", "Active"]);
  });

  test("test_1237_t03_only_what_changed_is_sent_and_listed", () => {
    expect(patchOf(FDE, { roles: ["sbam-fde"] })).toBeNull();
    expect(patchOf(FDE, { roles: ["sbam-admin"], active: true })).toEqual({
      roles: ["sbam-admin"],
    });
    expect(patchOf(FDE, { active: false })).toEqual({ active: false });
    const edits = new Map([[FDE.id, { roles: ["sbam-admin" as const], active: false }]]);
    expect(changes([ADMIN, FDE], edits, "Acme")).toEqual([
      { row: "fde-A1", col: "Role", oldV: "FDE", newV: "Admin" },
      { row: "fde-A1", col: "Status", oldV: "Active", newV: "Deactivated" },
    ]);
  });

  test("test_1237_t04_the_last_admin_and_self_rules_refuse_before_sending", () => {
    expect(refusal(ADMIN, { active: false }, { soleAdmin: true })).toMatch(/active admin/);
    expect(refusal(ADMIN, { roles: ["sbam-fde"] }, { soleAdmin: true })).toMatch(/active admin/);
    expect(refusal(ADMIN, { active: false }, { myId: ADMIN.id, soleAdmin: false })).toMatch(
      /own account/,
    );
    expect(refusal(FDE, { roles: [] }, { soleAdmin: false })).toMatch(/at least one role/);
    expect(refusal(FDE, { active: false }, { soleAdmin: true })).toBeNull();
  });
});
