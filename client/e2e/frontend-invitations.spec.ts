import { auditPage } from "./accessibility";
import { expect, test } from "@playwright/test";

const invitation = {
  id: "d37cd201-5708-4d64-81e9-ce972e44d73d",
  email: "person@example.com",
  roles: ["sbam-fde"],
  state: "PENDING",
  created_at: "2026-12-01T00:00:00Z",
  expires_at: "2026-12-20T00:00:00Z",
  last_sent_at: "2026-12-01T00:00:00Z",
  resend_count: 0,
  accepted_at: null,
  row_version: 1,
};

for (const width of [1280, 390]) {
  test(`invitation management, creation, resend and revoke at ${width}px`, async ({
    page,
    baseURL,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    const pageErrors: string[] = [];
    const warnings: string[] = [];
    page.on("pageerror", (error) => pageErrors.push(error.message));
    page.on("console", (message) => {
      if (message.type() === "warning") warnings.push(message.text());
    });
    await page
      .context()
      .addCookies([{ name: "sbam_dev_roles", value: "sbam-admin", url: baseURL! }]);
    let row = { ...invitation };
    const creates: string[] = [];
    await page.route("**/api/proxy/api/v1/**", async (route) => {
      const req = route.request();
      const path = new URL(req.url()).pathname.replace("/api/proxy/api/v1", "");
      const json = (body: unknown, status = 200) =>
        route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
      if (path === "/admin/invitations" && req.method() === "GET")
        return json({ invitations: [row] });
      if (
        ["/admin/invitations", "/admin/memberships/invitations"].includes(path) &&
        req.method() === "POST"
      ) {
        creates.push(path);
        expect(req.headers()["idempotency-key"]).toBeTruthy();
        expect(req.postDataJSON()).toEqual({ email: "new@example.com", roles: ["sbam-fde"] });
        return json({ ...row, email: "new@example.com" }, 201);
      }
      if (path === `/admin/invitations/${row.id}/resend`) {
        expect(req.headers()["if-match"]).toBe('"1"');
        expect(req.headers()["idempotency-key"]).toBeTruthy();
        row = { ...row, resend_count: 1, row_version: 2 };
        return json(row);
      }
      if (path === `/admin/invitations/${row.id}/revoke`) {
        expect(req.headers()["if-match"]).toBe('"2"');
        row = { ...row, state: "REVOKED", row_version: 3 };
        return json(row);
      }
      return json({ code: "NOT_FOUND" }, 404);
    });
    await page.goto("/admin/invitations");
    await expect(page.getByText("person@example.com", { exact: true })).toBeVisible();
    for (const existing of [false, true]) {
      await page.getByRole("button", { name: "Send invitation", exact: true }).click();
      const dialog = page.getByRole("dialog");
      const email = dialog.getByLabel("Email", { exact: true });
      await expect(email).toBeFocused();
      await email.fill("new@example.com");
      if (existing)
        await dialog
          .getByRole("radio", { name: "Existing account joining this workspace" })
          .check();
      await dialog.getByRole("button", { name: "Continue invitation" }).click();
      await expect(dialog).toHaveCount(0);
      await expect(
        page.getByText("Invitation for new@example.com queued for delivery."),
      ).toBeVisible();
    }
    expect(creates).toEqual(["/admin/invitations", "/admin/memberships/invitations"]);
    await page.getByRole("button", { name: "Resend invitation for person@example.com" }).click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Resend invitation", exact: true })
      .click();
    await expect(page.getByText(/previous link no longer works/)).toBeVisible();
    await page.getByRole("button", { name: "Revoke invitation for person@example.com" }).click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Revoke invitation", exact: true })
      .click();
    await expect(page.getByText("Revoked", { exact: true })).toBeVisible();
    await expect(
      page.getByRole("button", { name: "Revoke invitation for person@example.com" }),
    ).toHaveCount(0);
    await auditPage(page, test.info(), "frontend-invitations-1");
    await page.screenshot({
      path: test.info().outputPath(`invitations-${width}.png`),
      fullPage: true,
    });
    const dimensions = await page.evaluate(() => ({
      width: document.documentElement.clientWidth,
      scroll: document.documentElement.scrollWidth,
    }));
    expect(dimensions.scroll).toBeLessThanOrEqual(dimensions.width);
    expect(pageErrors).toEqual([]);
    expect(warnings.filter((message) => /circular references|hydration/i.test(message))).toEqual(
      [],
    );
  });
}

test("public invitation strips credential and retries a temporary failure without requiring sign-in", async ({
  page,
}) => {
  let attempts = 0;
  await page.route("**/api/invitations/accept", (route) => {
    expect(route.request().postDataJSON()).toEqual({ token: "a".repeat(43) });
    return route.fulfill({
      status: ++attempts === 1 ? 503 : 200,
      contentType: "application/json",
      body: JSON.stringify({ state: "ACCEPTED" }),
    });
  });
  await page.goto(`/accept-invitation?token=${"a".repeat(43)}`);
  await expect(page).toHaveURL(/\/accept-invitation$/);
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("Invitation accepted", { exact: true })).toBeVisible();
  await expect(page.getByText(/Account setup may take a moment/)).toBeVisible();
  expect(attempts).toBe(2);
  await auditPage(page, test.info(), "frontend-invitations-2");
  await page.screenshot({
    path: test.info().outputPath("invitation-accepted.png"),
    fullPage: true,
  });
});
