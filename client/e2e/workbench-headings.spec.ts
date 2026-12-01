import { expect, test, type Page, type Route } from "@playwright/test";

// #1226: every workbench screen has exactly one H1 and no empty heading. The API is faked at the proxy.

const PROJECT = "0190f3a2-7b1c-7d4e-8f00-000000000001";
const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({
    status,
    contentType: status >= 400 ? "application/problem+json" : "application/json",
    body: JSON.stringify(body),
  });

async function open(page: Page, baseURL: string, goal: string | null, hash = "") {
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-fde", url: baseURL }]);
  await page.route("**/api/proxy/api/v1/**", (route) => {
    const p = new URL(route.request().url()).pathname.replace("/api/proxy/api/v1", "");
    if (p === `/projects/${PROJECT}/goal`) return json(route, { goal, isatvon: [] });
    if (p === `/projects/${PROJECT}/documents`)
      return json(route, { items: [], next_cursor: null });
    if (p === `/projects/${PROJECT}/knowledge`) return json(route, { versions: [] });
    if (p === `/projects/${PROJECT}/pipeline`)
      return json(route, {
        state: "IDLE",
        steps: [],
        counts: { uploaded: 0, parsed: 0, rejected: 0, failed: 0 },
      });
    return json(route, { type: "about:blank", title: "Not found", status: 404 }, 404);
  });
  await page.goto(`/projects/${PROJECT}/workbench${hash}`);
}

const headings = (page: Page) =>
  page.evaluate(() =>
    [...document.querySelectorAll("h1, h2, h3, h4, h5, h6")].map((h) => ({
      level: h.tagName,
      text: (h.textContent ?? "").trim(),
    })),
  );

test("tc21_t01 the goal screen has one H1, the goal heading, and no empty heading", async ({
  page,
  baseURL,
}) => {
  await open(page, baseURL!, null);
  const h1 = page.locator("h1");
  await expect(h1).toHaveCount(1, { timeout: 30_000 });
  await expect(h1).toHaveClass(/goal-head/);
  await expect(h1).toBeVisible();
  expect((await headings(page)).filter((h) => !h.text)).toEqual([]);
});

test("tc21_t02 a screen after the goal has exactly one H1", async ({ page, baseURL }) => {
  await open(page, baseURL!, "Build an AI agent that automates quoting for estimators in Pune");
  await expect(page.locator("#ws-title")).toBeAttached({ timeout: 30_000 });
  await expect(page.locator("h1")).toHaveCount(1);
  await expect(page.locator("h1")).toHaveText("Upload");
  await page.goto(`/projects/${PROJECT}/workbench#/rag/review`);
  await expect(page.locator("#ws-title")).toContainText("Results", { timeout: 30_000 });
  await expect(page.locator("h1")).toHaveCount(1);
  expect((await headings(page)).filter((h) => !h.text)).toEqual([]);
});
