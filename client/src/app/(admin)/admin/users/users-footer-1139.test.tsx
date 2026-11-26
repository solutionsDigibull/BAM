import { screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { fakeApi, renderWithRefine, user } from "../projects/test-harness";

import { UsersScreen } from "./users-screen";

const LIST = "GET /admin/users";
const ADMIN_A = user("0190f3a2-7b1c-7d4e-8f00-0000000000a1", "admin-A", ["sbam-admin"]);
const FDE_A1 = user("0190f3a2-7b1c-7d4e-8f00-0000000000f1", "fde-A1");

afterEach(() => vi.unstubAllGlobals());

const footer = () => document.querySelector(".ph-status")!;

// Admin Users BUG-05 / TC-04 (#1139): the footer shows no count until the list has loaded.
describe("the Users & Roles footer count (#1139)", { timeout: 20_000 }, () => {
  test("test_1139_t01_no_zero_users_while_loading", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    const { fetchMock } = fakeApi({ [LIST]: { body: { items: [ADMIN_A, FDE_A1] } } });
    const answer = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (...args) => {
      await gate; // the list stays loading until released
      return answer(...args);
    });
    renderWithRefine(<UsersScreen />);
    expect(footer().textContent).toBe("");
    expect(screen.queryByText("0 users")).toBeNull();
    release();
    await waitFor(() => expect(footer().textContent).toBe("2 users"));
  });

  test("test_1139_t02_the_count_after_load_with_a_singular_for_one", async () => {
    fakeApi({ [LIST]: { body: { items: [ADMIN_A] } } });
    renderWithRefine(<UsersScreen />);
    await waitFor(() => expect(footer().textContent).toBe("1 user"));
  });
});
