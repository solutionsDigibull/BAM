import { auditPage } from "./accessibility";
import { expect, test } from "@playwright/test";

const admin = {
  id: "0190f3a2-7b1c-7d4e-8f00-0000000000a1",
  email: "admin@example.com",
  display_name: "Admin",
  portal_roles: ["sbam-admin"],
  status: "ACTIVE",
  last_login_at: null,
  created_at: "2026-12-01T00:00:00Z",
  row_version: 1,
};
const approvalId = "d37cd201-5708-4d64-81e9-ce972e44d73d";

for (const width of [1280, 390]) {
  test(`SF-13 admin invite approval, recovery and keyboard submission at ${width}px`, async ({
    page,
    baseURL,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await page
      .context()
      .addCookies([{ name: "sbam_dev_roles", value: "sbam-admin", url: baseURL! }]);
    const writes: { path: string; body: unknown }[] = [];
    let confirms = 0;
    let statusReads = 0;
    let statusAvailable = false;
    await page.route("**/api/proxy/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace("/api/proxy/api/v1", "");
      const reply = (body: unknown, status = 200) =>
        route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
      if (request.method() === "POST") writes.push({ path, body: request.postDataJSON() });
      if (path.startsWith("/admin/provisioning-operations/")) {
        if (!statusAvailable) return reply({ code: "NOT_FOUND" }, 404);
        statusReads++;
        return reply({
          operation_id: "d37cd201-5708-4d64-81e9-ce972e44d73e",
          source_kind: "CREATE",
          checkpoint: statusReads === 1 ? "ACTIVE" : "COMPLETE",
          subject_email: "new@example.com",
          created_at: "2026-12-13T00:00:00Z",
          updated_at: "2026-12-13T00:01:00Z",
          fence: 1,
        });
      }
      if (path === "/admin/users" && request.method() === "GET") return reply({ items: [admin] });
      if (path === "/me")
        return reply({
          user: admin,
          tenant: { name: "Example" },
          roles: ["sbam-admin"],
          assigned_projects: [],
        });
      // DIG-40 (#1545): Invite user creates an invitation; the server refuses the admin role there too.
      if (path === "/admin/invitations" && request.method() === "GET") return reply({ items: [] });
      if (path === "/admin/invitations" && request.method() === "POST")
        return reply(
          {
            code: "FORBIDDEN",
            detail:
              "The admin role is granted only through an approval (POST /admin/privileged-accounts/intent).",
          },
          403,
        );
      if (path === "/admin/account-approvals") {
        expect(request.postDataJSON()).toEqual({
          purpose: "CREATE",
          target_email: "new@example.com",
        });
        expect(request.headers()["idempotency-key"]).toBeTruthy();
        return reply({ approval_id: approvalId, expires_in_seconds: 600 }, 201);
      }
      if (path === `/admin/account-approvals/${approvalId}/confirm`) {
        if (++confirms === 1) return reply({ detail: "The approval code is not correct." }, 400);
        expect(request.postDataJSON()).toEqual({ code: "012345" });
        return reply({ state: "CONSUMED", operation_id: "d37cd201-5708-4d64-81e9-ce972e44d73e" });
      }
      return reply({ code: "NOT_FOUND", title: "Not found" }, 404);
    });
    await page.goto("/admin/users");
    await page.getByRole("button", { name: "Invite user", exact: true }).click();
    const dialog = page.getByRole("dialog");
    const email = dialog.getByLabel("Email", { exact: true });
    await expect(email).toBeFocused();
    await email.fill("new@example.com");
    await dialog.getByLabel("Admin", { exact: true }).check();
    await dialog.getByRole("button", { name: "Send invite", exact: true }).click();
    await dialog.getByRole("button", { name: "Send approval code", exact: true }).click();
    const code = dialog.getByLabel("Approval code (6 digits)");
    await expect(code).toBeFocused();
    await expect(code).toHaveAttribute("autocomplete", "one-time-code");
    await code.fill("000000");
    await code.press("Enter");
    await expect(dialog.getByText(/The approval code is not correct/)).toBeVisible();
    await expect(code).toHaveValue("000000");
    await code.fill("012345");
    await code.press("Enter");
    await expect(dialog.getByText("Approval confirmed", { exact: true })).toBeVisible();
    await expect(
      dialog.getByText(/Approval confirmation is separate from account setup/),
    ).toBeVisible();
    await expect(dialog.getByText(/Live operation status is not available/)).toBeVisible();
    expect(writes).toHaveLength(4);
    const bounds = await dialog.boundingBox();
    expect(bounds!.x).toBeGreaterThanOrEqual(0);
    expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(width);
    await auditPage(page, test.info(), "frontend-approval-1");
    await page.screenshot({
      path: test.info().outputPath(`approval-${width}.png`),
      fullPage: true,
    });
    statusAvailable = true;
    await dialog.getByRole("button", { name: "Refresh account status" }).click();
    await expect(dialog.getByText(/Checkpoint: ACTIVE/)).toBeVisible();
    await expect(dialog.getByText(/Checkpoint: COMPLETE/)).toBeVisible();
    await expect(dialog.getByText(/Account setup is complete/)).toBeVisible();
    expect(statusReads).toBe(2);
    expect(writes).toHaveLength(4);
    await auditPage(page, test.info(), "provisioning-complete");
    await page.screenshot({
      path: test.info().outputPath(`provisioning-complete-${width}.png`),
      fullPage: true,
    });
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Invite user", exact: true })).toBeFocused();
  });
}

test("membership acceptance recovers without putting the token back in the URL", async ({
  page,
}) => {
  let attempts = 0;
  await page.route("**/api/proxy/api/v1/memberships/accept", (route) => {
    expect(route.request().postDataJSON()).toEqual({ token: "local-fixture-token" });
    return route.fulfill({
      status: ++attempts === 1 ? 503 : 200,
      contentType: "application/json",
      body: JSON.stringify(
        attempts === 1 ? {} : { name: "Example workspace", roles: ["sbam-fde"] },
      ),
    });
  });
  await page.goto("/accept-membership?token=local-fixture-token");
  await expect(page).toHaveURL(/\/accept-membership$/);
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("You joined Example workspace")).toBeVisible();
  expect(attempts).toBe(2);
});
