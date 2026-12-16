import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { Me } from "@/contracts";

import { fakeApi, problem, renderWithRefine, user } from "../projects/test-harness";

import { USER_EXISTS_MESSAGE } from "./user-api";
import { UsersScreen } from "./users-screen";

const LIST = "GET /admin/users"; // the list and the active-admin count (query string ignored)
const ADMIN_A = user("0190f3a2-7b1c-7d4e-8f00-0000000000a1", "admin-A", ["sbam-admin"]);
const ADMIN_B = user("0190f3a2-7b1c-7d4e-8f00-0000000000a2", "admin-B", ["sbam-admin"]);
const FDE_A1 = user("0190f3a2-7b1c-7d4e-8f00-0000000000f1", "fde-A1");
const ME: Me = {
  user: { id: ADMIN_A.id, email: ADMIN_A.email, display_name: "admin-A" } as Me["user"],
  tenant: { id: "t", name: "Acme", keycloak_org_id: null } as Me["tenant"],
  roles: ["sbam-admin"],
  assigned_projects: [],
};

afterEach(() => vi.unstubAllGlobals());

const WAIT = { timeout: 15_000 };
async function row(container: HTMLElement, id: string) {
  return waitFor(() => {
    const el = container.querySelector(`.ag-row[row-id="${id}"]`);
    if (!el) throw new Error("row not rendered yet");
    return el as HTMLElement;
  }, WAIT);
}
const menuItem = (name: RegExp) => screen.findByRole("menuitem", { name });

describe("Admin · User Management in the UI team's grid (#1237)", { timeout: 40_000 }, () => {
  test("test_1237_t01_the_wireframe_columns_and_the_users_rows", async () => {
    fakeApi({ [LIST]: { body: { items: [ADMIN_A, FDE_A1] } }, "GET /me": { body: ME } });
    renderWithRefine(<UsersScreen />);
    expect(await screen.findByText(FDE_A1.email!, {}, WAIT)).toBeDefined();
    for (const h of ["User ID", "Name", "Email", "Role", "Workspace", "Last active", "Status"])
      expect(screen.getAllByText(h).length).toBeGreaterThan(0);
    expect(screen.getByText("2 of 2 users")).toBeDefined();
    expect(screen.getAllByText("Active").length).toBeGreaterThan(0); // status chip
    expect(screen.getByText("Hover a header for its description.")).toBeDefined();
  });

  test("test_1237_t02_search_filters_the_rows", async () => {
    fakeApi({ [LIST]: { body: { items: [ADMIN_A, ADMIN_B, FDE_A1] } } });
    renderWithRefine(<UsersScreen />);
    await screen.findByText(FDE_A1.email!, {}, WAIT);
    fireEvent.change(screen.getByLabelText("Search User Management"), { target: { value: "fde" } });
    expect(await screen.findByText("1 of 3 users")).toBeDefined();
  });

  test("test_1237_t05_right_click_add_row_opens_invite_and_sends_it", async () => {
    const api = fakeApi({
      [LIST]: { body: { items: [ADMIN_A] } },
      "POST /admin/invitations": problem(409, "USER_EXISTS"), // DIG-40: the invite is an invitation
    });
    const { container } = renderWithRefine(<UsersScreen />);
    fireEvent.contextMenu(await row(container, ADMIN_A.id));
    fireEvent.click(await menuItem(/Add row/));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Email"), {
      target: { value: " fde3@acme.com " },
    });
    const send = within(dialog).getByRole("button", { name: "Send invite" });
    await waitFor(() => expect((send as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(send);
    expect(await within(dialog).findByText(USER_EXISTS_MESSAGE, {}, WAIT)).toBeDefined();
    const post = api.calls.find((c) => c.method === "POST")!;
    expect(JSON.parse(String(post.init.body))).toEqual({
      email: "fde3@acme.com",
      roles: ["sbam-fde"],
    });
  });

  test("dig18 a visible Invite user button opens the invite window, with no right-click", async () => {
    fakeApi({ [LIST]: { body: { items: [ADMIN_A] } } });
    renderWithRefine(<UsersScreen />);
    fireEvent.click(await screen.findByRole("button", { name: "Invite user" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Email")).toBeDefined();
    expect(within(dialog).getByRole("button", { name: "Send invite" })).toBeDefined();
  });

  test("test_1237_t05_right_click_delete_row_deactivates_with_if_match", async () => {
    const api = fakeApi({
      [LIST]: { body: { items: [ADMIN_A, FDE_A1] } },
      [`PATCH /admin/users/${FDE_A1.id}`]: {
        body: { ...FDE_A1, status: "DEACTIVATED", row_version: 2 },
      },
    });
    const { container } = renderWithRefine(<UsersScreen />);
    fireEvent.contextMenu(await row(container, FDE_A1.id));
    fireEvent.click(await menuItem(/Delete row \(deactivate\)/));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Confirm deactivation"), {
      target: { value: FDE_A1.email },
    });
    const ok = within(dialog).getByRole("button", { name: "Deactivate" });
    await waitFor(() => expect((ok as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(ok);
    await waitFor(() => expect(api.calls.some((c) => c.method === "PATCH")).toBe(true));
    const patch = api.calls.find((c) => c.method === "PATCH")!;
    expect(JSON.parse(String(patch.init.body))).toEqual({ active: false });
    expect(new Headers(patch.init.headers).get("if-match")).toBe('"1"');
  });

  test("test_1237_t04_the_only_admin_and_yourself_cannot_be_deactivated", async () => {
    fakeApi({ [LIST]: { body: { items: [ADMIN_A, FDE_A1] } }, "GET /me": { body: ME } });
    const { container } = renderWithRefine(<UsersScreen />);
    fireEvent.contextMenu(await row(container, ADMIN_A.id));
    expect(await screen.findByText(/You can't deactivate your own account/)).toBeDefined();
    expect(screen.queryByRole("menuitem", { name: /Delete row/ })).toBeNull();
  });

  test("test_1237_t06_the_drawer_shows_profile_and_activity", async () => {
    const api = fakeApi({
      [LIST]: { body: { items: [ADMIN_A, FDE_A1] } },
      "GET /admin/audit": {
        body: {
          items: [
            {
              id: "a1",
              action: "USER_ROLES_CHANGED",
              entity_type: "user",
              entity_id: FDE_A1.id,
              actor_id: ADMIN_A.id,
              before: { roles: ["sbam-fde"] },
              after: { roles: ["sbam-admin"] },
              correlation_id: "c",
              created_at: "2026-11-20T10:00:00Z",
            },
          ],
        },
      },
    });
    renderWithRefine(<UsersScreen />);
    fireEvent.click(await screen.findByRole("button", { name: "Details for fde-A1" }, WAIT));
    const drawer = await screen.findByRole("dialog", { name: "Details for fde-A1" });
    expect(within(drawer).getByText(FDE_A1.email!)).toBeDefined();
    fireEvent.click(within(drawer).getByRole("tab", { name: "Activity" }));
    expect(await within(drawer).findByText("USER_ROLES_CHANGED")).toBeDefined();
    expect(
      api.calls.some((c) => c.path.startsWith("/admin/audit") && c.path.includes(FDE_A1.id)),
    ).toBe(true);
  });

  test("list error shows the problem detail with a retry", async () => {
    fakeApi({ [LIST]: problem(503, "IDP_UNAVAILABLE", "Try again shortly") });
    renderWithRefine(<UsersScreen />);
    expect(await screen.findByText("Try again shortly")).toBeDefined();
    expect(screen.getByRole("button", { name: "Retry" })).toBeDefined();
  });

  test("a display name with markup renders as literal text", async () => {
    const evil = { ...FDE_A1, display_name: "<img src=x onerror=alert(1)>" };
    fakeApi({ [LIST]: { body: { items: [ADMIN_A, evil] } } });
    const { container } = renderWithRefine(<UsersScreen />);
    expect(await screen.findByText("<img src=x onerror=alert(1)>", {}, WAIT)).toBeDefined();
    expect(container.querySelector(".ag-root img")).toBeNull();
  });
});
vi.mock("@/app/(auth)/actions", () => ({ verifyAdminApproval: vi.fn() }));
