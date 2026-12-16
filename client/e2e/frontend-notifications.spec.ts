import { auditPage } from "./accessibility";
import { expect, test } from "@playwright/test";

const project = "0190f3a2-7b1c-7d4e-8f00-000000000001";
const note = (id: number, title: string, link: string | null = null) => ({
  id: `0190f3a2-7b1c-7d4e-8f00-${String(id).padStart(12, "0")}`,
  project_id: project,
  workflow_id: null,
  type: "EXPORT_READY",
  title,
  body: "Your workflow export is ready to download.",
  link,
  created_at: "2026-12-01T00:00:00Z",
  read_at: null as string | null,
});

for (const width of [1280, 390]) {
  test(`notification recovery, keyboard reading and history at ${width}px`, async ({
    page,
    baseURL,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-fde", url: baseURL! }]);
    let available = false;
    let writes = 0;
    const notes = [
      note(1, "Export complete"),
      note(2, "Unavailable destination", "/projects/%2e%2e/admin/users"),
      note(3, "Older export"),
    ];
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("**/api/proxy/api/v1/**", (route) => {
      const url = new URL(route.request().url());
      const path = url.pathname.replace("/api/proxy/api/v1", "");
      const json = (body: unknown, status = 200) =>
        route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
      if (path === "/projects") return json({ items: [], next_cursor: null });
      if (path === "/notifications") {
        if (!available) return json({ detail: "Temporary interruption", status: 503 }, 503);
        return json({
          items: url.searchParams.has("cursor") ? [notes[2]] : notes.slice(0, 2),
          next_cursor: url.searchParams.has("cursor") ? null : "older",
        });
      }
      if (path === "/notifications/read-all") {
        notes.forEach((n) => {
          n.read_at = "2026-12-01T01:00:00Z";
        });
        return route.fulfill({ status: 204 });
      }
      if (path.endsWith("/read")) {
        if (++writes === 1) return json({ detail: "Temporary interruption", status: 503 }, 503);
        const id = path.split("/")[2];
        notes.find((n) => n.id === id)!.read_at = "2026-12-01T01:00:00Z";
        return route.fulfill({ status: 204 });
      }
      return json({ title: "Not found", status: 404 }, 404);
    });
    await page.goto("/projects");
    const bell = page.getByRole("button", { name: /^Notifications/ });
    await bell.click();
    const drawer = page.getByRole("dialog", { name: "Notifications" });
    const retry = drawer.getByRole("button", { name: "Retry notifications" });
    await expect(retry).toBeVisible();
    available = true;
    await retry.click();
    const first = drawer.getByRole("button", { name: "Export complete", exact: true });
    await first.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText("Could not mark as read. Try again.")).toBeVisible();
    await expect(drawer.getByText("New", { exact: true })).toHaveCount(2);
    await page.keyboard.press("Space");
    await expect(drawer.getByText("New", { exact: true })).toHaveCount(1);
    const unsafe = drawer.getByRole("button", { name: "Unavailable destination", exact: true });
    await unsafe.focus();
    await page.keyboard.press("Enter");
    await expect(drawer.getByText("New", { exact: true })).toHaveCount(0);
    await expect(page).toHaveURL(/\/projects$/);
    await drawer.getByRole("button", { name: "Load older notifications" }).click();
    await expect(drawer.getByRole("button", { name: "Older export", exact: true })).toBeVisible();
    await expect(drawer.getByText(/Live updates are paused/)).toBeVisible();
    await drawer.getByRole("button", { name: "Mark all read", exact: true }).click();
    await expect(drawer.getByText("New", { exact: true })).toHaveCount(0);
    await expect(page.getByText("Could not mark as read. Try again.")).toBeHidden();
    await expect(drawer.getByRole("button", { name: "Mark all read", exact: true })).toBeDisabled();
    expect(await page.evaluate(() => document.documentElement.scrollHeight <= innerHeight)).toBe(
      true,
    );
    await auditPage(page, test.info(), "frontend-notifications-1");
    await page.screenshot({ path: info.outputPath(`notifications-${width}.png`), fullPage: true });
    await drawer.getByRole("button", { name: "Show latest notifications" }).click();
    await expect(drawer.getByRole("button", { name: "Older export", exact: true })).toHaveCount(0);
    await page.keyboard.press("Escape");
    await expect(drawer).toBeHidden();
    await expect(bell).toBeFocused();
    expect(errors).toEqual([]);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
  });
}

test("Admin notification submits FDE reauthorization before project data access", async ({
  page,
  baseURL,
}) => {
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-admin", url: baseURL! }]);
  let projectReads = 0;
  const destination = `/projects/${project}/workbench#/validation/versions`;
  await page.route("**/api/proxy/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname.replace("/api/proxy/api/v1", "");
    if (path.startsWith("/projects")) projectReads++;
    return route.fulfill({
      contentType: "application/json",
      body: JSON.stringify(
        path === "/notifications"
          ? { items: [note(1, "Open export", destination)], next_cursor: null }
          : { invitations: [] },
      ),
    });
  });
  await page.goto("/admin/invitations");
  await page.evaluate(() => localStorage.setItem("sbam-admin-search-history-v1", "fixture"));
  await page.getByRole("button", { name: /^Notifications/ }).click();
  let submitted = "";
  await page.route("**/admin/invitations", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    submitted = route.request().postData() ?? "";
    await route.abort(); // stop before OAuth; server-action tests verify the target provider and return path
  });
  await page.getByRole("button", { name: "Open export", exact: true }).click();
  await expect.poll(() => submitted).toContain("fde");
  expect(submitted).toContain(project);
  expect(projectReads).toBe(0);
  expect(
    await page.evaluate(() => localStorage.getItem("sbam-admin-search-history-v1")),
  ).toBeNull();
});

test("the main workbench exposes the notification inbox on mobile", async ({
  page,
  baseURL,
}, info) => {
  await page.setViewportSize({ width: 390, height: 900 });
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-fde", url: baseURL! }]);
  await page.route("**/api/proxy/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    return route.fulfill({
      contentType: "application/json",
      body: JSON.stringify(
        path.endsWith("/pipeline")
          ? { state: "IDLE", steps: [], counts: {} }
          : path.endsWith("/sow")
            ? { current: null, approved: null }
            : path.endsWith("/knowledge")
              ? { versions: [] }
              : { items: [], next_cursor: null },
      ),
    });
  });
  await page.goto(`/projects/${project}/workbench#/goal`);
  const bell = page.getByRole("button", { name: /^Notifications/ });
  await expect(bell).toBeVisible();
  await bell.click();
  await expect(page.getByText("You're all caught up")).toBeVisible();
  await auditPage(page, test.info(), "frontend-notifications-2");
  await page.screenshot({
    path: info.outputPath("workbench-notifications-390.png"),
    fullPage: true,
  });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test("expired inbox offers session cleanup before signing in again", async ({ page, baseURL }) => {
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-fde", url: baseURL! }]);
  await page.route("**/api/proxy/api/v1/**", (route) =>
    route.fulfill({
      status: route.request().url().includes("/notifications") ? 401 : 200,
      contentType: "application/json",
      body: JSON.stringify({ items: [], next_cursor: null }),
    }),
  );
  await page.goto("/projects");
  await page.getByRole("button", { name: /^Notifications/ }).click();
  await expect(page.getByRole("link", { name: "Sign in again", exact: true })).toHaveAttribute(
    "href",
    "/api/session/end",
  );
  await expect(page.getByText("You're all caught up")).toHaveCount(0);
});
