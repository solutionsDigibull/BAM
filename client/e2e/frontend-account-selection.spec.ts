import { expect, test } from "@playwright/test";

const T1 = "0f8fad5b-d9cb-469f-a165-70867728950e";
const T2 = "11111111-1111-4111-8111-111111111111";
const workspaces = [
  { tenant_id: T1, name: "Alpha", roles: ["sbam-admin"] },
  { tenant_id: T2, name: "Beta", roles: ["sbam-fde"] },
];

for (const width of [1280, 390]) {
  test(`workspace recovery and explicit fresh verification at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    let lists = 0;
    let selections = 0;
    await page.route("**/api/workspace", (route) => {
      const req = route.request();
      if (req.method() === "GET")
        return route.fulfill({
          status: ++lists === 1 ? 503 : 200,
          contentType: "application/json",
          body: JSON.stringify({ decision: "pick", workspaces, current: null, portal: "admin" }),
        });
      selections++;
      expect(req.postDataJSON()).toEqual({ tenant_id: T1 });
      return route.fulfill({
        status: 401,
        contentType: "application/json",
        headers: {
          "www-authenticate":
            'Bearer error="insufficient_user_authentication", acr_values="2", max_age="300"',
        },
        body: "{}",
      });
    });
    await page.goto("/workspace?switch=1");
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByRole("button", { name: "Open Alpha" })).toBeVisible();
    await page.screenshot({
      path: test.info().outputPath(`workspace-picker-${width}.png`),
      fullPage: true,
    });
    await page.keyboard.press("Tab");
    await expect(page.getByRole("button", { name: "Open Alpha" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByText("Verify your sign-in", { exact: true })).toBeVisible();
    const form = page.getByRole("button", { name: "Verify sign-in" }).locator("..");
    await expect(form.locator('input[name="portal"]')).toHaveValue("admin");
    await expect(form.locator('input[name="tenant_id"]')).toHaveValue(T1);
    await expect(form.locator('input[name="acr"]')).toHaveValue("2");
    expect(selections).toBe(1);
    await page.screenshot({
      path: test.info().outputPath(`workspace-verify-${width}.png`),
      fullPage: true,
    });
  });
}

test("cross-portal workspace entry initiates reauthorization before any selection with the old client", async ({
  page,
}) => {
  let selections = 0;
  await page.route("**/api/workspace", (route) => {
    if (route.request().method() !== "GET") selections++;
    return route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({ decision: "pick", workspaces, current: null, portal: "admin" }),
    });
  });
  await page.goto("/workspace?switch=1");
  await page.evaluate(() => localStorage.setItem("sbam-admin-search-history-v1", "fixture search"));
  let submitted = "";
  await page.route("**/workspace?switch=1", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    submitted = route.request().postData() ?? "";
    await route.abort(); // stop before the real IdP; provider selection is covered by server-action tests
  });
  await page.getByRole("button", { name: "Open Beta" }).click();
  await expect.poll(() => submitted).toContain(T2);
  expect(submitted).toContain("fde");
  expect(selections).toBe(0);
  expect(
    await page.evaluate(() => localStorage.getItem("sbam-admin-search-history-v1")),
  ).toBeNull();
  await expect(page).toHaveURL(/\/workspace\?switch=1$/);
});
