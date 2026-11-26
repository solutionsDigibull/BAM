import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { fakeApi, renderWithRefine, user } from "../projects/test-harness";

import { PICK_A_ROLE_MESSAGE } from "./user-api";
import { UsersScreen } from "./users-screen";

const LIST = "GET /admin/users";
const ADMIN_A = user("0190f3a2-7b1c-7d4e-8f00-0000000000a1", "admin-A", ["sbam-admin"]);
const FDE_A1 = user("0190f3a2-7b1c-7d4e-8f00-0000000000f1", "fde-A1");

afterEach(() => vi.unstubAllGlobals());

// Admin Users BUG-06 / TC-18 (#1140): with no role ticked, the dialog says why Save is disabled.
describe("Change roles explains an empty selection (#1140)", { timeout: 20_000 }, () => {
  test("test_1140_t01_t02_no_role_shows_pick_at_least_one_and_a_role_clears_it", async () => {
    fakeApi({ [LIST]: { body: { items: [ADMIN_A, FDE_A1] } } });
    renderWithRefine(<UsersScreen />);
    fireEvent.click(await screen.findByRole("button", { name: /Change roles of fde-A1/ }));
    const dialog = await screen.findByRole("dialog");
    const save = within(dialog).getByRole("button", { name: "Save roles" }) as HTMLButtonElement;
    expect(within(dialog).queryByText(PICK_A_ROLE_MESSAGE)).toBeNull();

    fireEvent.click(within(dialog).getByRole("checkbox", { name: "FDE" })); // untick the only role
    expect(within(dialog).getByRole("alert").textContent).toBe(PICK_A_ROLE_MESSAGE);
    expect(save.disabled).toBe(true);

    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Admin" }));
    expect(within(dialog).queryByText(PICK_A_ROLE_MESSAGE)).toBeNull();
    expect(save.disabled).toBe(false);
  });

  test("test_1140_the_invite_dialog_keeps_the_same_words", () => {
    expect(PICK_A_ROLE_MESSAGE).toBe("Pick at least one role.");
  });
});
