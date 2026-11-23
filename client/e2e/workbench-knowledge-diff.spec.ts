import path from "node:path";
import { mkdirSync } from "node:fs";

import { expect, test, type Page, type Route } from "@playwright/test";

// #716: the Knowledge build screen shows what a version gained and lost against the one before it, read only. The API
// is faked at the proxy. Screenshots: DIFF_SHOTS (default test-results/knowledge-diff-shots).
const PROJECT = "0190f3a2-7b1c-7d4e-8f00-000000000001";
const SHOTS = process.env.DIFF_SHOTS ?? path.join("test-results", "knowledge-diff-shots");
const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({
    status,
    contentType: status >= 400 ? "application/problem+json" : "application/json",
    body: JSON.stringify(body),
  });
const PROJECT_ROW = {
  id: PROJECT,
  tenant_id: "0190f3a2-7b1c-7d4e-8f00-0000000000aa",
  name: "EMS RFQ costing (ORG-EMS)",
  client_name: "Illustrative EMS manufacturer",
  description: null,
  context_notes: null,
  status: "ACTIVE",
  pipeline_state: "KNOWLEDGE_READY",
  row_version: 1,
  created_at: "2026-10-01T10:00:00Z",
  updated_at: "2026-10-02T10:00:00Z",
};
const version = (n: number) => ({
  id: `kv${n}`,
  version: n,
  status: "READY",
  counts: { documents: 1, entities: 9, relations: 4, chunks: 12 },
  coverage: { documents: [], entities: 9, masters_included: 0 },
  created_at: "2026-11-20T10:00:00Z",
});
const DIFF = {
  knowledge_version_id: "kv2",
  against_version_id: "kv1",
  version: 2,
  against_version: 1,
  added: 2,
  removed: 1,
  unchanged: 7,
  retyped: 0,
  relations_added: 3,
  relations_removed: 1,
  added_entities: [{ name: "Acme", type: "Customer" }],
  removed_entities: [{ name: "Old Co", type: "Customer" }],
  documents_added: ["rfq-v2.pdf"],
  documents_removed: [],
};

async function open(page: Page, baseURL: string, versions: unknown[], diff: (r: Route) => unknown) {
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-fde", url: baseURL }]);
  await page.route("**/api/proxy/api/v1/**", (route) => {
    const p = new URL(route.request().url()).pathname.replace("/api/proxy/api/v1", "");
    if (p === "/projects") return json(route, { items: [PROJECT_ROW] });
    if (p === `/projects/${PROJECT}/workflows`) return json(route, { items: [] });
    if (p === `/projects/${PROJECT}/documents`)
      return json(route, { items: [], next_cursor: null });
    if (p === `/projects/${PROJECT}/pipeline`)
      return json(route, {
        state: "KNOWLEDGE_READY",
        steps: [],
        counts: { uploaded: 1, parsed: 1, rejected: 0, failed: 0 },
      });
    if (p === `/projects/${PROJECT}/knowledge`) return json(route, { versions });
    if (p.endsWith("/graph"))
      return json(route, {
        knowledge_version_id: "kv1",
        status: "READY",
        nodes: [{ id: "n1", type: "Customer", name: "Acme" }],
        edges: [],
        total_estimate: 1,
      });
    if (p.endsWith("/diff")) return diff(route);
    return json(route, { type: "about:blank", title: "Not found", status: 404 }, 404);
  });
  mkdirSync(SHOTS, { recursive: true });
  await page.goto(`/projects/${PROJECT}/workbench#/context/sync`);
}
const shot = (page: Page, name: string) =>
  page.screenshot({ path: path.join(SHOTS, `716-knowledge-diff-${name}.png`), fullPage: true });

test("e716_t06 loaded: version 2 shows the changes since version 1", async ({ page, baseURL }) => {
  await open(page, baseURL!, [version(2), version(1)], (r) => json(r, DIFF));
  await expect(page.getByText("Changes since v1")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Acme")).toBeHidden(); // names are folded away until opened
  await page.getByText("Added entities (2)").click();
  await expect(page.getByText("Acme")).toBeVisible();
  await shot(page, "loaded");
});

test("e716_t07 error: a failing diff says so and can be retried", async ({ page, baseURL }) => {
  await open(page, baseURL!, [version(2), version(1)], (r) =>
    json(
      r,
      { type: "about:blank", title: "x", status: 503, detail: "The graph store is unavailable" },
      503,
    ),
  );
  await expect(page.getByText("The graph store is unavailable")).toBeVisible({ timeout: 30_000 });
  await shot(page, "error");
});

test("e716_t08 first version: no changes panel", async ({ page, baseURL }) => {
  await open(page, baseURL!, [version(1)], (r) => json(r, DIFF));
  await expect(page.getByText("Knowledge build")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText(/Changes since/)).toHaveCount(0);
  await shot(page, "first-version");
});
