import { screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { fakeApi, renderWithRefine, user } from "../projects/test-harness";

import { UsersScreen } from "./users-screen";

const LIST = "GET /admin/users";
const ADMIN_A = user("0190f3a2-7b1c-7d4e-8f00-0000000000a1", "admin-A", ["sbam-admin"]);
const ADMIN_B = user("0190f3a2-7b1c-7d4e-8f00-0000000000a2", "admin-B", ["sbam-admin"]);
const OLD = user("0190f3a2-7b1c-7d4e-8f00-0000000000f2", "fde-old", ["sbam-fde"], "DEACTIVATED");

afterEach(() => vi.unstubAllGlobals());

// Admin Users BUG-03 / TC-14 (#1137): the Actions column is pinned to the right edge, so it is never scrolled off.
describe("the Users & Roles Actions column (#1137)", { timeout: 20_000 }, () => {
  test("test_1137_t01_the_actions_column_and_its_buttons_are_fixed_right", async () => {
    fakeApi({ [LIST]: { body: { items: [ADMIN_A, ADMIN_B, OLD] } } });
    renderWithRefine(<UsersScreen />);
    const deactivate = await screen.findByRole("button", { name: "Deactivate admin-B" });
    const header = screen.getByRole("columnheader", { name: /Actions/i });
    expect(header.className).toContain("ant-table-cell-fix-right");
    for (const button of [
      deactivate,
      screen.getByRole("button", { name: "Change roles of admin-B" }),
      screen.getByRole("button", { name: "Reactivate fde-old" }),
    ])
      expect(button.closest("td")!.className).toContain("ant-table-cell-fix-right");
  });
});
