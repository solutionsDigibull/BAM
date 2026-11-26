import { expect, test, type Page } from "@playwright/test";

// #1174 (TC-20): an empty Projects grid has no horizontal scrollbar; with rows the grid still scrolls.
// The API is faked at the proxy like admin-projects.spec.ts.

const PROJECT = {
  id: "0190f3a2-7b1c-7d4e-8f00-000000000001",
  tenant_id: "0190f3a2-7b1c-7d4e-8f00-0000000000aa",
  name: "EMS RFQ costing (ORG-EMS)",
  client_name: "Illustrative EMS manufacturer",
  description: null,
  context_notes: null,
  status: "ACTIVE",
  pipeline_state: "IDLE",
  row_version: 1,
  created_at: "2026-10-14T10:00:00Z",
  updated_at: "2026-10-14T10:00:00Z",
};

const open = async (page: Page, baseURL: string, items: unknown[]) => {
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-admin", url: baseURL }]);
  await page.route("**/api/proxy/api/v1/**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ items }),
    }),
  );
  await page.goto("/admin/projects");
};

const metrics = (page: Page) =>
  page.locator(".ant-table-content").evaluate((el) => ({
    scrollWidth: el.scrollWidth,
    clientWidth: el.clientWidth,
    headers: [...el.querySelectorAll("th")].map((th) => th.getBoundingClientRect().width),
  }));

test("tc20_t01 an empty grid has no horizontal scroll and sane header widths", async ({
  page,
  baseURL,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await open(page, baseURL!, [{ ...PROJECT, status: "ARCHIVED" }]); // none active: the empty Active tab
  await expect(page.getByText("No active projects.")).toBeVisible();
  const m = await metrics(page);
  expect(m.scrollWidth).toBeLessThanOrEqual(m.clientWidth);
  expect(m.headers).toHaveLength(5);
  for (const w of m.headers) expect(w).toBeGreaterThan(40); // none collapsed
  expect(m.headers.reduce((a, b) => a + b, 0)).toBeLessThanOrEqual(m.clientWidth + 1);
});

test("tc20_t02 with rows the grid still scrolls on a narrow screen", async ({ page, baseURL }) => {
  await page.setViewportSize({ width: 760, height: 800 });
  await open(page, baseURL!, [PROJECT]);
  await expect(page.getByRole("table").getByText(PROJECT.name, { exact: true })).toBeVisible();
  const m = await metrics(page);
  expect(m.scrollWidth).toBeGreaterThan(m.clientWidth);
  await expect(page.getByRole("button", { name: `Edit ${PROJECT.name}` })).toBeVisible(); // fixed-right
});
