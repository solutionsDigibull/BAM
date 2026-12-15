import { expect, test, type Page, type Route } from "@playwright/test";

// E2.6 Users & Roles, now User Management in the UI team grid (#1237). Like admin-projects.spec.ts: the default project runs `next dev` with the dev role
// cookie and no sbam-api, so the API is faked at the proxy (`/api/proxy/api/v1/**`).

const signInAs = async (page: Page, roles: string, baseURL: string) => {
  await page.context().addCookies([{ name: "sbam_dev_roles", value: roles, url: baseURL }]);
};

const ADMIN_A = {
  id: "0190f3a2-7b1c-7d4e-8f00-0000000000a1",
  email: "admin-a@acme.com",
  display_name: "admin-A",
  portal_roles: ["sbam-admin"],
  status: "ACTIVE",
  last_login_at: "2026-10-15T08:00:00Z",
  created_at: "2026-10-14T09:00:00Z",
  row_version: 1,
};

test("e2_6_t06 FDE on /admin/users gets Forbidden and no data request", async ({
  page,
  baseURL,
}) => {
  await signInAs(page, "sbam-fde", baseURL!);
  const apiCalls: string[] = [];
  page.on("request", (r) => r.url().includes("/api/proxy/") && apiCalls.push(r.url()));
  await page.goto("/admin/users");
  await expect(page.getByText("Forbidden")).toBeVisible();
  await expect(page.locator(".adm-sheet")).toHaveCount(0);
  expect(apiCalls).toEqual([]);
});

test("e2_6_t03 admin invites fde3@acme.com as FDE and the invitation is listed as Pending (DIG-40)", async ({
  page,
  baseURL,
}) => {
  await signInAs(page, "sbam-admin", baseURL!);
  const invitations: Record<string, unknown>[] = [];
  let invite: unknown;
  const json = (route: Route, body: unknown, status = 200) =>
    route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

  await page.route("**/api/proxy/api/v1/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname.replace("/api/proxy/api/v1", "");
    if (req.method() === "GET" && path === "/admin/users") return json(route, { items: [ADMIN_A] });
    if (req.method() === "GET" && path === "/admin/invitations")
      return json(route, { invitations });
    if (req.method() === "POST" && path === "/admin/invitations") {
      invite = req.postDataJSON();
      const body = invite as { email: string; roles: string[] };
      const created = {
        id: "0190f3a2-7b1c-7d4e-8f00-0000000000f3",
        email: body.email,
        roles: body.roles,
        state: "PENDING",
        created_at: "2026-12-14T09:00:00Z",
        expires_at: "2026-12-21T09:00:00Z",
        last_sent_at: "2026-12-14T09:00:00Z",
        resend_count: 0,
        accepted_at: null,
        row_version: 1,
      };
      invitations.push(created);
      return json(route, created, 201);
    }
    return json(route, { status: 404, title: "Not found", code: "NOT_FOUND" }, 404);
  });

  await page.goto("/admin/users");
  await expect(page.getByText("1 of 1 users")).toBeVisible();
  await expect(page.getByText("0 pending · 0 in all")).toBeVisible();
  // Right-click the table, then "Add row": a user is invited by email, not typed in (#1237).
  await page.locator(`.ag-row[row-id="${ADMIN_A.id}"]`).first().click({ button: "right" });
  await page.getByRole("menuitem", { name: /Add row/ }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Email").fill("fde3@acme.com");
  await dialog.getByRole("button", { name: "Send invite" }).click();

  await expect(page.getByText("Invite sent to fde3@acme.com")).toBeVisible();
  const listed = page.locator(".adm-invitations tr", { hasText: "fde3@acme.com" });
  await expect(listed.getByText("Pending")).toBeVisible();
  await expect(page.getByText("1 pending · 1 in all")).toBeVisible();
  expect(invite).toEqual({ email: "fde3@acme.com", roles: ["sbam-fde"] });
});
