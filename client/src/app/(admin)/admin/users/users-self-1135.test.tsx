import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { fakeApi, renderWithRefine, user } from "../projects/test-harness";

import { SELF_DEACTIVATE_MESSAGE } from "./user-api";
import { UsersScreen } from "./users-screen";

const LIST = "GET /admin/users";
const ADMIN_A = user("0190f3a2-7b1c-7d4e-8f00-0000000000a1", "admin-A", ["sbam-admin"]);
const FDE_A1 = user("0190f3a2-7b1c-7d4e-8f00-0000000000f1", "fde-A1", ["sbam-admin", "sbam-fde"]);
const ME = {
  user: { id: ADMIN_A.id, keycloak_sub: ADMIN_A.id, tenant_id: "t", email: ADMIN_A.email },
  tenant: null,
  roles: ["sbam-admin"],
  assigned_projects: [],
};

afterEach(() => vi.unstubAllGlobals());

const button = (name: string) =>
  screen.findByRole("button", { name }) as Promise<HTMLButtonElement>;

// Admin Users BUG-01 / TC-21 (#1135): the signed-in admin's own row can't be deactivated.
describe("an admin cannot deactivate themselves (#1135)", { timeout: 20_000 }, () => {
  test("test_1135_t01_own_row_disabled_with_a_reason_other_rows_enabled", async () => {
    // Two active admins, so the last-admin rule is not what disables it.
    fakeApi({ [LIST]: { body: { items: [ADMIN_A, FDE_A1] } }, "GET /me": { body: ME } });
    renderWithRefine(<UsersScreen />);
    const own = await button("Deactivate admin-A");
    await waitFor(() => expect(own.disabled).toBe(true));
    expect((await button("Deactivate fde-A1")).disabled).toBe(false);
    expect((await button("Change roles of admin-A")).disabled).toBe(false);

    // A disabled button gets no mouse events, so the reason is on the span around it.
    fireEvent.mouseOver(own.parentElement!);
    const tip = await screen.findByRole("tooltip", {}, { timeout: 3000 });
    expect(within(tip).getByText(SELF_DEACTIVATE_MESSAGE)).toBeTruthy();
  });

  test("test_1135_without_me_the_rows_behave_as_before", async () => {
    fakeApi({
      [LIST]: { body: { items: [ADMIN_A, FDE_A1] } },
      "GET /me": { status: 500, body: { code: "INTERNAL", status: 500, title: "boom" } },
    });
    renderWithRefine(<UsersScreen />);
    expect((await button("Deactivate admin-A")).disabled).toBe(false); // the API still refuses it (409)
  });
});
