import { expect, test, type Page } from "@playwright/test";

import {
  archive,
  guard,
  keycloakLogin,
  newProject,
  openWorkbench,
  selectWorkspace,
  signedIn,
  tenantOf,
  USERS,
} from "./stack";

// #1574 (E-RB.5): responsive layout + navigation smoke at a mobile viewport, against the real stack. Real
// Keycloak logins, real API; nothing is faked. A smoke check only (not a visual-regression suite), scoped to
// the two portal shells (portal-shell.tsx):
//   - FdeShell: an antd Layout.Sider, breakpoint="lg", collapsedWidth={0}; onBreakpoint auto-collapses below
//     ~992px and a labelled burger (aria-controls="portal-nav") takes its place.
//   - AdminFrame: its own "(max-width: 640px)" phone state; a burger (aria-controls="portal-nav", class
//     "icon-btn af-burger") opens a `data-drawer` overlay revealing <aside id="portal-nav">, and below 640px the
//     Admin | Admin Masters switch (ModeToggle, nav[aria-label="Admin mode"]) moves from the top bar into it.
test.beforeAll(({ baseURL }) => guard(baseURL));
test.use({ viewport: { width: 390, height: 844 } });

/**
 * No horizontal scrollbar at this viewport: none of the app's own top-level content is wider than the
 * viewport. Measured per body child (excluding Next's dev-only "nextjs-portal" overlay, a custom element
 * `next dev` appends next to the app root for its build/error indicator) rather than
 * `document.documentElement` directly, so a real-stack run (always `next dev`, compose/docker/web.Dockerfile's
 * `dev` target) agrees with a production build, which never renders that overlay.
 */
async function assertNoHorizontalOverflow(page: Page, label: string) {
  const overflow = await page.evaluate(() => {
    const viewportWidth = document.documentElement.clientWidth;
    return Array.from(document.body.children)
      .filter((el) => el.tagName.toLowerCase() !== "nextjs-portal")
      .some((el) => el.scrollWidth > viewportWidth + 1);
  });
  expect(overflow, `${label}: no horizontal overflow at 390x844`).toBe(false);
}

/** Fully on-screen at this viewport: nothing clipped off the left or right edge. */
async function assertOnScreen(page: Page, locator: ReturnType<Page["locator"]>, label: string) {
  const box = await locator.boundingBox();
  expect(box, `${label} has a bounding box`).not.toBeNull();
  expect(box!.x, `${label} not clipped at the left edge`).toBeGreaterThanOrEqual(0);
  expect(box!.x + box!.width, `${label} not clipped at the right edge`).toBeLessThanOrEqual(
    page.viewportSize()!.width,
  );
}

test("test_resp_t01_admin_mobile_nav", async ({ page }) => {
  await keycloakLogin(page, "admin", USERS.adminA);
  await page.waitForURL("**/admin/**");
  await selectWorkspace(page, tenantOf(USERS.adminA));
  await page.reload();
  await page.waitForURL("**/admin/**");

  await assertNoHorizontalOverflow(page, "admin shell, nav collapsed");

  // Below 640px Navigate starts collapsed behind the burger; the top bar's own controls stay reachable.
  const burger = page.getByRole("button", { name: /Open navigation|Close navigation/ });
  await expect(burger).toBeVisible();
  await expect(burger).toHaveAttribute("aria-label", "Open navigation");
  await expect(burger).toHaveAttribute("aria-controls", "portal-nav");
  await assertOnScreen(page, burger, "burger button");

  const accountMenu = page.getByRole("button", { name: "Account menu" });
  await expect(accountMenu).toBeVisible();
  await assertOnScreen(page, accountMenu, "account menu button");

  const nav = page.locator("#portal-nav");
  await expect(nav).toBeHidden();

  // The portal switcher is reachable and usable (no clipped menu item) without ever navigating away here.
  await accountMenu.click();
  const switchItem = page.getByRole("menuitem", { name: /FDE portal/ });
  await expect(switchItem).toBeVisible();
  await assertOnScreen(page, switchItem, "FDE portal switch menuitem");
  await page.keyboard.press("Escape");
  await expect(switchItem).toBeHidden();

  // Opening the drawer reveals Navigate; the Admin | Admin Masters switch moves into it at phone widths (#869).
  await burger.click();
  await expect(burger).toHaveAttribute("aria-label", "Close navigation");
  await expect(nav).toBeVisible();
  await expect(nav).toHaveAttribute("aria-label", "Navigate");
  await assertOnScreen(page, nav, "Navigate drawer");

  const modeSwitch = nav.getByRole("navigation", { name: "Admin mode" });
  await expect(modeSwitch).toBeVisible();
  await expect(modeSwitch.getByRole("link", { name: "Admin", exact: true })).toBeVisible();
  await expect(modeSwitch.getByRole("link", { name: "Admin Masters" })).toBeVisible();

  const firstNavItem = nav.locator("a.nv-item").first();
  await expect(firstNavItem).toBeVisible();
  await assertOnScreen(page, firstNavItem, "first Navigate item");

  await assertNoHorizontalOverflow(page, "admin shell, nav open");

  // Escape closes the drawer again (AdminFrame's own keydown handler), back to the collapsed state.
  await page.keyboard.press("Escape");
  await expect(burger).toHaveAttribute("aria-label", "Open navigation");
  await expect(nav).toBeHidden();
});

test("test_resp_t02_fde_mobile_workbench", async ({ page, browser }) => {
  await keycloakLogin(page, "fde", USERS.fdeA);
  await page.waitForURL("**/projects");
  await selectWorkspace(page, tenantOf(USERS.fdeA));
  await page.reload();
  await page.waitForURL("**/projects");

  const admin = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(admin, "E15 responsive smoke", USERS.fdeA);
  try {
    // The portal shell (and its Account menu / Sider) only renders inside the (fde)-grouped project pages,
    // never the bare /projects landing page (confirmed in e01-portal-switch.spec.ts).
    await page.goto(`/projects/${project}/knowledge`);

    // Below antd's "lg" breakpoint (~992px, well above 390px) the Sider auto-collapses to width 0 and its own
    // labelled burger takes its place (FdeShell: onBreakpoint sets collapsed + narrow together).
    const burger = page.getByRole("button", { name: /Open navigation|Close navigation/ });
    await expect(burger).toBeVisible();
    await expect(burger).toHaveAttribute("aria-label", "Open navigation");
    await expect(burger).toHaveAttribute("aria-controls", "portal-nav");
    await assertOnScreen(page, burger, "burger button");

    const nav = page.locator("#portal-nav");
    await expect(nav).toBeHidden();
    await assertNoHorizontalOverflow(page, "fde shell, nav collapsed");

    await burger.click();
    await expect(burger).toHaveAttribute("aria-label", "Close navigation");
    await expect(nav).toBeVisible();

    const firstMenuItem = nav.getByRole("menuitem").first();
    await expect(firstMenuItem).toBeVisible();
    await assertOnScreen(page, firstMenuItem, "first nav menuitem");
    await assertNoHorizontalOverflow(page, "fde shell, nav open");

    await burger.click();
    await expect(burger).toHaveAttribute("aria-label", "Open navigation");
    await expect(nav).toBeHidden();

    // The seeded project's main workbench renders without horizontal overflow.
    await openWorkbench(page, project);
    await expect(page.locator("main").first()).toBeVisible();
    await assertNoHorizontalOverflow(page, "workbench");
  } finally {
    await archive(admin, project);
  }
});
