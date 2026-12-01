import { expect, test, type Page } from "@playwright/test";

// MUI-6 (#785): the admin shell and /login-admin in the approved BuLLM look. The default project runs
// `next dev` with the dev role cookie and no sbam-api, so the API is faked at the proxy.

const asAdmin = async (page: Page, baseURL: string) => {
  await page
    .context()
    .addCookies([{ name: "sbam_dev_roles", value: "sbam-admin,sbam-fde", url: baseURL }]);
  await page.route(/\/api\/proxy\/api\/v1\/.*/, (route) =>
    route.fulfill({ contentType: "application/json", body: JSON.stringify({ items: [] }) }),
  );
};

const noOverflow = async (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);

for (const width of [320, 390]) {
  test(`mui_6_t08 no page overflow at ${width}px on /admin/projects and /login-admin`, async ({
    page,
    baseURL,
  }) => {
    await page.setViewportSize({ width, height: 800 });
    await asAdmin(page, baseURL!);
    await page.goto("/admin/projects");
    const burger = page.getByRole("button", { name: "Open navigation" });
    await expect(burger).toBeVisible();
    await expect.poll(() => noOverflow(page)).toBe(true); // the sider's collapse animates on first load
    await burger.click(); // the open nav overlays the page, it doesn't widen it
    await expect(page.getByRole("button", { name: "Close navigation" })).toBeVisible();
    await expect.poll(() => noOverflow(page)).toBe(true); // the sider's collapse animates on first load

    await page.context().clearCookies();
    await page.goto("/login-admin");
    await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
    await expect.poll(() => noOverflow(page)).toBe(true); // the sider's collapse animates on first load
  });
}

test("mui_6_t09 theme toggle persists across reloads and the account menu signs out", async ({
  page,
  baseURL,
}) => {
  await asAdmin(page, baseURL!);
  await page.goto("/admin/projects");
  const shell = page.locator(".portal-shell");
  await expect(shell).toHaveAttribute("data-theme", "light");
  await page.getByRole("button", { name: "Switch to dark mode" }).click();
  await expect(shell).toHaveAttribute("data-theme", "dark");
  await page.reload();
  await expect(page.locator(".portal-shell")).toHaveAttribute("data-theme", "dark");

  const avatar = page.getByRole("button", { name: "Account menu" });
  await avatar.click();
  const menu = page.getByRole("menu", { name: "Account" });
  await expect(menu.getByRole("menuitem", { name: "FDE portal" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(menu).toHaveCount(0);
  await expect(avatar).toBeFocused();
  await avatar.click();
  await menu.getByRole("menuitem", { name: "Sign out" }).click();
  await page.waitForURL(/\/login-(admin|fde)/);
});

test("mui_6_t10 /login-admin is the BuLLM login with the admin choices", async ({ page }) => {
  await page.goto("/login-admin");
  await expect(page.getByRole("heading", { name: "Welcome back" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign in as Admin" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign in as Super-admin" })).toBeVisible();
  await expect(page.getByRole("link", { name: "FDE? Use the FDE login" })).toBeVisible();
});

// MUI-9 (#972) PR 1: the admin pages in the FDE Workbench frame.
const SHOTS = process.env.SHOTS_DIR;
const slow = expect.configure({ timeout: 45_000 }); // next dev compiles each route on first visit

const SRIM = {
  defaults: {
    orchestration: { router: "Temporal", trigger: "HTTP_POST_Payload_plus_Variables" },
    execution: { engine: "FastMCP_Execution_Engine" },
    gateway: { route_via: "MCP_Jungle_Gateway_Reverse_Proxy" },
    persistence: { database: "PostgreSQL", action: "Execute_SQL_Queries_via_Postgres_MCP" },
    audit: { telemetry: "PostgreSQL_Audit_Logs" },
    ui: { target: "SRIM_UI_Canvas", method: "Embedded_iFrames_Widgets" },
  },
  is_default: true,
};

const asAdminWithPages = async (page: Page, baseURL: string) => {
  await asAdmin(page, baseURL);
  await page.route(/\/api\/proxy\/api\/v1\/admin\/srim-defaults/, (route) =>
    route.fulfill({ contentType: "application/json", body: JSON.stringify(SRIM) }),
  );
};

const PAGES = [
  ["/admin/projects", "Projects"],
  ["/admin/settings", "System Settings"],
  ["/admin/users", "User Management"],
  ["/admin/activity", "Activity"],
  ["/admin/filetypes", "File Type & Standardization"],
  ["/admin/observability", "Observability"],
  ["/admin/evals", "Evals"],
  ["/admin/models", "Model Switching"],
  ["/admin/registry", "Runtime registry"],
  ["/admin/integrations", "Tool Setup & Integrations"],
  ["/admin/srim-defaults", "SRIM runtime defaults"],
  ["/admin/token-caps", "Token caps"],
  ["/admin/licenses", "License & Payments"],
] as const;

for (const theme of ["light", "dark"] as const) {
  test(`mui_9_t05 each admin page loads in the frame with its kicker and title (${theme})`, async ({
    page,
    baseURL,
  }) => {
    test.setTimeout(240_000); // six routes, each compiled by next dev on first visit
    await asAdminWithPages(page, baseURL!);
    await page.addInitScript((t) => window.localStorage.setItem("sbam-admin-theme", t), theme);
    for (const [path, title] of PAGES) {
      await page.goto(path);
      const head = page.locator(".ph-title");
      await slow(head.locator(".ph-kicker")).toHaveText("Admin");
      await slow(head.locator(".ph-name")).toHaveText(title);
      await expect(page.locator(".admin-frame")).toHaveAttribute("data-theme", theme);
      await expect(page.locator("#portal-nav [aria-current=page]")).toBeVisible();
      if (SHOTS) await page.screenshot({ path: `${SHOTS}/${path.split("/").pop()}-${theme}.png` });
    }
    // Inter is loaded for the admin routes
    const font = await page
      .locator(".admin-frame")
      .evaluate((el) => getComputedStyle(el).fontFamily);
    expect(font).toMatch(/Inter/);
  });
}

for (const width of [320, 390]) {
  test(`mui_9_t06 ${width}px: no overflow, the hamburger opens NAVIGATE, the scrim closes it`, async ({
    page,
    baseURL,
  }) => {
    await page.setViewportSize({ width, height: 800 });
    await asAdminWithPages(page, baseURL!);
    await page.goto("/admin/users");
    const nav = page.locator("#portal-nav");
    await slow(page.getByRole("button", { name: "Open navigation" })).toBeVisible();
    await expect(nav).toBeHidden();
    await expect.poll(() => noOverflow(page)).toBe(true);
    await page.getByRole("button", { name: "Open navigation" }).click();
    await expect(nav).toBeVisible();
    await expect.poll(() => noOverflow(page)).toBe(true);
    await page.mouse.click(width - 5, 790); // the scrim, outside the drawer
    await expect(nav).toBeHidden();
  });
}

test("mui_9_t07 the Admin <-> Masters switch round-trip keeps the session", async ({
  page,
  baseURL,
}) => {
  await asAdminWithPages(page, baseURL!);
  await page.goto("/admin/projects");
  const toggle = page.getByRole("navigation", { name: "Admin mode" });
  await slow(toggle.getByRole("link", { name: "Admin", exact: true })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await toggle.getByRole("link", { name: "Admin Masters" }).click();
  await slow(page).toHaveURL(/\/admin\/masters$/);
  await slow(
    page.locator("#portal-nav").getByRole("link", { name: "Tenant masters" }),
  ).toBeVisible();
  await toggle.getByRole("link", { name: "Admin", exact: true }).click();
  await slow(page).toHaveURL(/\/admin\/projects$/); // never sent back to a login page
  await slow(
    page.locator("#portal-nav").getByRole("link", { name: "Users & Roles" }),
  ).toBeVisible();
});

test("mui_9_t08 dark mode: no white or #e5e7eb background on the admin pages", async ({
  page,
  baseURL,
}) => {
  test.setTimeout(240_000);
  await asAdminWithPages(page, baseURL!);
  await page.addInitScript(() => window.localStorage.setItem("sbam-admin-theme", "dark"));
  for (const [path, title] of PAGES) {
    await page.goto(path);
    await slow(page.locator(".ph-name")).toHaveText(title);
    await expect(page.locator(".admin-frame")).toHaveAttribute("data-theme", "dark");
    const light = await page.evaluate(() =>
      [...document.querySelectorAll("body *")]
        .filter((el) => !el.closest("img") && el.getClientRects().length > 0)
        .filter((el) =>
          ["rgb(255, 255, 255)", "rgb(229, 231, 235)"].includes(
            getComputedStyle(el).backgroundColor,
          ),
        )
        .map((el) => `${el.tagName}.${el.className}`),
    );
    expect(light, path).toEqual([]);
  }
});

// MUI-9 (#972) PR 1b: the Workbench look inside the admin pages.
const PROJECT = {
  id: "0190f3a2-7b1c-7d4e-8f00-000000000001",
  tenant_id: "0190f3a2-7b1c-7d4e-8f00-0000000000aa",
  name: "EMS RFQ costing",
  client_name: null,
  description: null,
  context_notes: null,
  status: "ACTIVE",
  pipeline_state: "IDLE",
  row_version: 1,
  created_at: "2026-10-14T10:00:00Z",
  updated_at: "2026-10-14T10:00:00Z",
};
const user = (id: string, name: string, roles: string[]) => ({
  id: `0190f3a2-7b1c-7d4e-8f00-0000000000${id}`,
  email: `${name}@acme.example`,
  display_name: name,
  portal_roles: roles,
  status: "ACTIVE",
  last_login_at: null,
  created_at: "2026-10-14T09:00:00Z",
  row_version: 1,
});
const USERS = [user("a1", "admin-A", ["sbam-admin"]), user("f1", "fde-A1", ["sbam-fde"])];

const asAdminWithData = async (page: Page, baseURL: string) => {
  await asAdmin(page, baseURL);
  await page.route(/\/api\/proxy\/api\/v1\/admin\/(projects|users)(\/[^/?]+)?(\?.*)?$/, (route) => {
    const path = new URL(route.request().url()).pathname;
    const body = path.endsWith("/admin/projects")
      ? { items: [PROJECT] }
      : path.endsWith("/admin/users")
        ? { items: USERS }
        : PROJECT;
    return route.fulfill({
      contentType: "application/json",
      headers: { etag: '"1"' },
      body: JSON.stringify(body),
    });
  });
};

// The admin dialogs and the button that opens each one.
const DIALOGS = [
  ["/admin/projects", "Projects", { name: "New project" }],
  ["/admin/projects", "Projects", { name: `Edit ${PROJECT.name}` }],
  ["/admin/projects", "Projects", { name: `FDEs of ${PROJECT.name}` }],
  ["/admin/projects", "Projects", { name: `Archive ${PROJECT.name}` }],
] as const;

// Every open admin dialog: the Workbench surface (radius 14 or the drawer's 14px left edge, a blurred backdrop)
// and, in dark mode, no antd white panel anywhere inside it.
const dialogStyle = (page: Page) =>
  page.evaluate(() => {
    const box = document.querySelector(".ant-modal-content, .ant-drawer-content-wrapper")!;
    const mask = document.querySelector(".ant-modal-mask, .ant-drawer-mask")!;
    const root = box.closest(".ant-modal-root, .ant-drawer")!;
    const white = [...root.querySelectorAll("*")]
      .filter((el) => el.getClientRects().length > 0)
      .filter((el) => getComputedStyle(el).backgroundColor === "rgb(255, 255, 255)")
      .map((el) => `${el.tagName}.${el.className}`);
    return {
      radius: getComputedStyle(box).borderTopLeftRadius,
      blur: getComputedStyle(mask).backdropFilter,
      white,
    };
  });

const openEach = async (page: Page, theme: "light" | "dark") => {
  await page.addInitScript((t) => window.localStorage.setItem("sbam-admin-theme", t), theme);
  for (const [path, title, trigger] of DIALOGS) {
    if (!page.url().endsWith(path)) await page.goto(path);
    await slow(page.locator(".ph-name")).toHaveText(title);
    const button = page.getByRole("button", trigger).first();
    await slow(button).toBeEnabled();
    await button.click();
    const dialog = page.getByRole("dialog");
    await slow(dialog).toBeVisible();
    await expect.poll(() => dialogStyle(page).then((s) => s.radius)).toBe("14px");
    const style = await dialogStyle(page);
    expect(style.blur, trigger.name).toBe("blur(2px)");
    if (theme === "dark") expect(style.white, trigger.name).toEqual([]);
    // Esc reaches the dialog once its open animation has moved the focus inside it.
    await expect
      .poll(() =>
        page.evaluate(() => !!document.activeElement?.closest(".ant-modal-wrap, .ant-drawer")),
      )
      .toBe(true);
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect(button, trigger.name).toBeFocused();
  }
};

test("mui_9_t25 each admin dialog opens in the Workbench style, closes on Esc and returns focus", async ({
  page,
  baseURL,
}) => {
  test.setTimeout(240_000);
  await asAdminWithData(page, baseURL!);
  await openEach(page, "light");
});

for (const width of [390, 320]) {
  test(`mui_9_t26 ${width}px: the top bar is one 56px row and the page doesn't scroll sideways`, async ({
    page,
    baseURL,
  }) => {
    await page.setViewportSize({ width, height: 800 });
    await asAdminWithData(page, baseURL!);
    for (const path of ["/admin/projects", "/admin/users"]) {
      await page.goto(path);
      await slow(page.locator(".ph-name")).toBeVisible();
      const bar = await page.locator(".af-top").boundingBox();
      expect(bar!.height).toBeLessThanOrEqual(57); // 56 + the env-marker border
      await expect.poll(() => noOverflow(page)).toBe(true);
    }
    // The Admin | Admin Masters switch lives in the NAVIGATE drawer on phones.
    await expect(page.getByRole("navigation", { name: "Admin mode" })).toBeHidden();
    await page.getByRole("button", { name: "Open navigation" }).click();
    const toggle = page.getByRole("navigation", { name: "Admin mode" });
    await expect(toggle.getByRole("link", { name: "Admin Masters" })).toBeVisible();
    await expect.poll(() => noOverflow(page)).toBe(true);
  });
}

test("mui_9_t27 dark mode: no antd white modal or drawer background on any admin dialog", async ({
  page,
  baseURL,
}) => {
  test.setTimeout(240_000);
  await asAdminWithData(page, baseURL!);
  await openEach(page, "dark");
});
