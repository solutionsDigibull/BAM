import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { fakeApi, renderWithRefine, user } from "@/app/(admin)/admin/projects/test-harness";
import { UsersScreen } from "@/app/(admin)/admin/users/users-screen";

import { PageHead } from "./page-head";

vi.mock("@/app/(auth)/actions", () => ({ verifyAdminApproval: vi.fn() }));

afterEach(() => vi.unstubAllGlobals());

// Admin Users BUG-04 / TC-03 (#1138): the page heading is announced with a space between kicker and title.
describe("the PageHead heading's accessible name (#1138)", { timeout: 20_000 }, () => {
  test("test_1138_t01_kicker_and_title_are_separate_words", () => {
    render(<PageHead kicker="Admin" title="Users & Roles" />);
    const heading = screen.getByRole("heading", { level: 1, name: "Admin Users & Roles" });
    expect(heading.textContent).toBe("AdminUsers & Roles"); // the visible text and its CSS "·" are unchanged
  });

  test("test_1138_t02_the_user_management_screen_heading", async () => {
    fakeApi({
      "GET /admin/users": {
        body: { items: [user("0190f3a2-7b1c-7d4e-8f00-0000000000a1", "admin-A", ["sbam-admin"])] },
      },
    });
    renderWithRefine(<UsersScreen />);
    expect(
      await screen.findByRole("heading", { level: 1, name: "Admin User Management" }),
    ).toBeTruthy();
  });
});
