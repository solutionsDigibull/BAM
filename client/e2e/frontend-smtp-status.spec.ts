import { expect, test } from "@playwright/test";

import { auditPage } from "./accessibility";
import { json, signInAs } from "./admin-masters-fake";

for (const width of [1280, 390]) {
  test(`operator email status recovers without exposing configuration at ${width}px`, async ({
    page,
    baseURL,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await signInAs(page, "super-admin", baseURL!);
    let reads = 0;
    let recovered = false;
    let healthy = false;
    await page.route("**/api/proxy/api/v1/**", async (route) => {
      const path = new URL(route.request().url()).pathname.replace("/api/proxy/api/v1", "");
      expect(route.request().method()).toBe("GET");
      if (path === "/admin/settings") return json(route, { rows: [] }, 200, { etag: '"1"' });
      // EmailDomainPolicy (settings-screen.tsx) always mounts alongside this section and reads
      // EmailPolicyView, whose `domains` field is not optional in the contract.
      if (path === "/admin/org/email-policy")
        return json(route, { mode: "any", domains: [], is_default: true });
      if (path === "/admin/smtp/status") {
        reads++;
        if (!recovered) return json(route, { status: 503 }, 503);
        return json(route, {
          configured: true,
          host_set: true,
          from_set: true,
          last_send: {
            ok: healthy,
            at: "2026-12-13T00:00:00Z",
            error_class: healthy ? null : "ConnectionError",
          },
          password: "never-render-secret",
        });
      }
      return json(route, { items: [] });
    });
    await page.goto("/admin/settings");
    const section = page.getByRole("region", { name: "Email delivery", exact: true });
    await expect(section.getByText(/currently unavailable/)).toBeVisible();
    recovered = true;
    await section.getByRole("button", { name: "Refresh email status" }).click();
    await expect(section.getByText(/the last send failed/)).toBeVisible();
    await expect(section.getByText(/ConnectionError/)).toBeVisible();
    await auditPage(page, info, "smtp-last-send-failed");
    await page.screenshot({ path: info.outputPath(`smtp-failed-${width}.png`), fullPage: true });
    healthy = true;
    await section.getByRole("button", { name: "Refresh email status" }).focus();
    await page.keyboard.press("Enter");
    await expect(section.getByText(/the last send succeeded/)).toBeVisible();
    await expect(page.getByText("never-render-secret")).toHaveCount(0);
    expect(reads).toBeGreaterThanOrEqual(3);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
  });
}

test("ordinary Admin never mounts or reads operator email status", async ({ page, baseURL }) => {
  await signInAs(page, "sbam-admin", baseURL!);
  let reads = 0;
  await page.route("**/api/proxy/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/smtp/status")) reads++;
    if (path.endsWith("/admin/settings")) return json(route, { rows: [] });
    if (path.endsWith("/admin/org/email-policy"))
      return json(route, { mode: "any", domains: [], is_default: true });
    return json(route, { items: [] });
  });
  await page.goto("/admin/settings");
  await expect(page.getByRole("heading", { name: /System Settings/ })).toBeVisible();
  await expect(page.getByRole("region", { name: "Email delivery" })).toHaveCount(0);
  expect(reads).toBe(0);
});

test("operator status remains available when the settings table cannot load", async ({
  page,
  baseURL,
}) => {
  await signInAs(page, "super-admin", baseURL!);
  await page.route("**/api/proxy/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/admin/settings"))
      return json(route, { status: 404, detail: "Settings table unavailable" }, 404);
    if (path.endsWith("/admin/org/email-policy"))
      return json(route, { mode: "any", domains: [], is_default: true });
    if (path.endsWith("/smtp/status"))
      return json(route, {
        configured: false,
        host_set: false,
        from_set: false,
        last_send: { ok: false, at: null, error_class: null },
      });
    return json(route, { items: [] });
  });
  await page.goto("/admin/settings");
  await expect(page.getByText("Settings table unavailable")).toBeVisible();
  await expect(
    page.getByRole("region", { name: "Email delivery" }).getByText("Email is not configured"),
  ).toBeVisible();
});
