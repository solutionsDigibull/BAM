import { auditPage } from "./accessibility";
import { expect, test } from "@playwright/test";

test("ordinary Refine expiry performs one full navigation through session cleanup", async ({
  page,
  baseURL,
}) => {
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-admin", url: baseURL! }]);
  await page.route("**/api/proxy/api/v1/**", (route) =>
    route.fulfill({
      status: 401,
      contentType: "application/json",
      body: JSON.stringify({ title: "Session ended", status: 401 }),
    }),
  );
  let navigations = 0;
  let reads = 0;
  page.on("request", (request) => {
    if (
      new URL(request.url()).pathname.endsWith("/admin/projects") &&
      request.url().includes("/api/proxy/")
    )
      reads++;
  });
  await page.route("**/api/session/end", (route) => {
    expect(route.request().isNavigationRequest()).toBe(true);
    navigations++;
    return route.fulfill({ status: 303, headers: { location: "/login?error=SessionExpired" } });
  });
  await page.goto("/admin/projects");
  await expect(page).toHaveURL(/\/login\?error=SessionExpired$/);
  expect(navigations).toBe(1);
  // Development mounting can start a second initial read; 401s must not enter the default retry cycle.
  expect(reads).toBeLessThanOrEqual(2);
});

for (const width of [1280, 390]) {
  test(`fresh assurance remains distinct from expired-session cleanup at ${width}px`, async ({
    page,
    baseURL,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page
      .context()
      .addCookies([{ name: "sbam_dev_roles", value: "sbam-admin", url: baseURL! }]);
    let cleanup = 0;
    await page.route("**/api/session/end", (route) => {
      cleanup++;
      return route.abort();
    });
    await page.route("**/api/proxy/api/v1/**", (route) => {
      const challenged = new URL(route.request().url()).pathname.endsWith("/admin/projects");
      return route.fulfill({
        status: challenged ? 401 : 200,
        contentType: "application/json",
        headers: challenged
          ? {
              "www-authenticate": 'Bearer error="insufficient_user_authentication", acr_values="2"',
            }
          : {},
        body: JSON.stringify(
          challenged
            ? { status: 401, detail: "Fresh sign-in required" }
            : { items: [], next_cursor: null },
        ),
      });
    });
    await page.goto("/admin/projects");
    const link = page.getByRole("link", { name: "Verify sign-in", exact: true });
    await expect(link).toBeVisible();
    const target = new URL((await link.getAttribute("href"))!, baseURL);
    expect(target.pathname).toBe("/api/session/verify");
    expect(target.searchParams.get("next")).toBe("/admin/projects");
    expect(target.searchParams.get("acr")).toBe("2");
    await auditPage(page, test.info(), "frontend-session-recovery-1");
    await page.screenshot({ path: info.outputPath(`session-verify-${width}.png`), fullPage: true });
    if (width === 1280) {
      await page.getByRole("button", { name: "Switch to dark mode", exact: true }).click();
      await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
      // Wait for the link color transitions before measuring contrast or archiving evidence.
      await page
        .locator(".nv-item,.eg-opt")
        .evaluateAll((elements) =>
          Promise.all(
            elements.flatMap((element) => element.getAnimations().map((a) => a.finished)),
          ),
        );
      const contrast = await page.locator(".nv-item").evaluateAll((elements) => {
        function luminance(color: string) {
          const values = color
            .match(/[\d.]+/g)!
            .slice(0, 3)
            .map(Number)
            .map((v) => {
              const c = v / 255;
              return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
            });
          return values[0]! * 0.2126 + values[1]! * 0.7152 + values[2]! * 0.0722;
        }
        return elements.map((element) => {
          let ancestor: Element | null = element;
          while (ancestor && getComputedStyle(ancestor).backgroundColor === "rgba(0, 0, 0, 0)")
            ancestor = ancestor.parentElement;
          const foreground = luminance(getComputedStyle(element).color);
          const background = luminance(getComputedStyle(ancestor!).backgroundColor);
          return {
            label: element.textContent,
            ratio:
              (Math.max(foreground, background) + 0.05) / (Math.min(foreground, background) + 0.05),
          };
        });
      });
      for (const item of contrast) expect(item.ratio, item.label!).toBeGreaterThanOrEqual(4.5);
      await auditPage(page, test.info(), "frontend-session-recovery-2");
      await page.screenshot({
        path: info.outputPath("session-verify-dark-1280.png"),
        fullPage: true,
      });
    }
    let verified = false;
    await page.route("**/api/session/verify?**", (route) => {
      verified = route.request().isNavigationRequest();
      return route.fulfill({ status: 204 }); // stop before real OAuth; the handler's client binding is unit-tested
    });
    await link.focus();
    await page.evaluate(() =>
      localStorage.setItem("sbam-admin-search-history-v1", "fixture search"),
    );
    await page.keyboard.press("Enter");
    await expect.poll(() => verified).toBe(true);
    expect(cleanup).toBe(0);
    expect(
      await page.evaluate(() => localStorage.getItem("sbam-admin-search-history-v1")),
    ).toBeNull();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
  });
}
