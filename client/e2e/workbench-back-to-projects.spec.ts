import { expect, test, type Route } from "@playwright/test";

// #1225: the workbench logo leads back to the FDE's Your projects page. The API is faked at the proxy.

const PROJECT = "0190f3a2-7b1c-7d4e-8f00-000000000001";
const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({
    status,
    contentType: status >= 400 ? "application/problem+json" : "application/json",
    body: JSON.stringify(body),
  });

test("tc20_t02 clicking the workbench logo opens Your projects", async ({ page, baseURL }) => {
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-fde", url: baseURL! }]);
  await page.route("**/api/proxy/api/v1/**", (route) => {
    const p = new URL(route.request().url()).pathname.replace("/api/proxy/api/v1", "");
    if (p === "/projects")
      return json(route, {
        items: [{ id: PROJECT, name: "Test project for FDE", pipeline_state: "IDLE" }],
        next_cursor: null,
      });
    if (p === `/projects/${PROJECT}/documents`)
      return json(route, { items: [], next_cursor: null });
    if (p === `/projects/${PROJECT}/pipeline`)
      return json(route, {
        state: "IDLE",
        steps: [],
        counts: { uploaded: 0, parsed: 0, rejected: 0, failed: 0 },
      });
    return json(route, { type: "about:blank", title: "Not found", status: 404 }, 404);
  });
  await page.goto(`/projects/${PROJECT}/workbench`);
  // The logo is the link that wraps the brand image. The boot-error page has a second link with the same
  // name (the "Your projects" button). That is intentional, not a bug to rename away: both go to /projects,
  // and links to the same target should share one accessible name (modern-web-guidance, accessibility:
  // "Avoid inconsistent link text"). So look the logo up structurally, never by name alone.
  await page
    .getByRole("link", { name: "Your projects" })
    .filter({ has: page.getByRole("img") })
    .click({ timeout: 30_000 });
  await expect(page).toHaveURL(/\/projects$/);
  await expect(page.getByRole("heading", { name: "Your projects" })).toBeVisible({
    timeout: 30_000,
  });
  await expect(page.getByRole("link", { name: /Test project for FDE/ })).toBeVisible();
});
