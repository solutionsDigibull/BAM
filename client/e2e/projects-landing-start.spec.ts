import { expect, test } from "@playwright/test";

// #1221: the Start link on the FDE landing keeps its dark label on hover and on keyboard focus; the global Ant Design
// a:hover colour used to turn it light blue. The API is faked at the proxy.

const DARK = "rgb(22, 16, 8)";

test.beforeEach(async ({ page, baseURL }) => {
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-fde", url: baseURL! }]);
  await page.route("**/api/proxy/api/v1/**", (route) => {
    const p = new URL(route.request().url()).pathname.replace("/api/proxy/api/v1", "");
    if (p === "/projects")
      return route.fulfill({
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              id: "0190f3a2-7b1c-7d4e-8f00-000000000001",
              name: "Test project for FDE",
              pipeline_state: "IDLE",
            },
          ],
          next_cursor: null,
        }),
      });
    return route.fulfill({ status: 404, contentType: "application/problem+json", body: "{}" });
  });
  await page.goto("/projects");
});

const start = (page: import("@playwright/test").Page) => page.locator("a.pl-open").first();

test("tc05_t01 hovering the Start link keeps its dark label", async ({ page }) => {
  await start(page).hover({ timeout: 20_000 });
  await expect(start(page)).toHaveCSS("color", DARK);
});

test("tc05_t02 keyboard focus on the Start link keeps its dark label", async ({ page }) => {
  await expect(start(page)).toBeVisible({ timeout: 20_000 });
  await start(page).focus();
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Tab");
  await expect(start(page)).toBeFocused();
  await expect(start(page)).toHaveCSS("color", DARK);
});
