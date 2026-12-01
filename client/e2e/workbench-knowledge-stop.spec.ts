import { expect, test, type Route } from "@playwright/test";

// #1199: Stop on a running knowledge build asks first, sends the cancel and then reads "Stopping…" until the worker
// ends the version. The API is faked at the proxy, like workbench-knowledge-diff.spec.ts.
const PROJECT = "0190f3a2-7b1c-7d4e-8f00-000000000001";
const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({
    status,
    contentType: status >= 400 ? "application/problem+json" : "application/json",
    body: JSON.stringify(body),
  });
const BUILDING = {
  id: "kv1",
  version: 1,
  status: "BUILDING",
  counts: { documents: 1, entities: 0, relations: 0, chunks: 0 },
  coverage: { documents: [], entities: 0, masters_included: 0 },
  created_at: "2026-11-27T10:00:00Z",
};

test("e1199_t01 Stop -> confirm -> Stopping…", async ({ page, baseURL }) => {
  const cancels: string[] = [];
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-fde", url: baseURL! }]);
  await page.route("**/api/proxy/api/v1/**", (route) => {
    const p = new URL(route.request().url()).pathname.replace("/api/proxy/api/v1", "");
    if (p === "/projects")
      return json(route, {
        items: [
          {
            id: PROJECT,
            tenant_id: "0190f3a2-7b1c-7d4e-8f00-0000000000aa",
            name: "EMS RFQ costing (ORG-EMS)",
            client_name: "Illustrative EMS manufacturer",
            description: null,
            context_notes: null,
            status: "ACTIVE",
            pipeline_state: "KNOWLEDGE_BUILDING",
            row_version: 1,
            created_at: "2026-10-01T10:00:00Z",
            updated_at: "2026-10-02T10:00:00Z",
          },
        ],
      });
    if (p === `/projects/${PROJECT}/workflows`) return json(route, { items: [] });
    if (p === `/projects/${PROJECT}/documents`)
      return json(route, { items: [], next_cursor: null });
    if (p === `/projects/${PROJECT}/pipeline`)
      return json(route, {
        state: "KNOWLEDGE_BUILDING",
        steps: [],
        counts: { uploaded: 1, parsed: 1, rejected: 0, failed: 0 },
      });
    if (p === `/projects/${PROJECT}/knowledge`) return json(route, { versions: [BUILDING] });
    if (p === `/projects/${PROJECT}/knowledge/kv1/cancel`) {
      cancels.push(route.request().headers()["idempotency-key"] ?? "");
      return json(route, { ...BUILDING, project_id: PROJECT }, 202);
    }
    return json(route, { type: "about:blank", title: "Not found", status: 404 }, 404);
  });
  await page.goto(`/projects/${PROJECT}/workbench#/context/sync`);
  await page.getByRole("button", { name: "Stop the knowledge build" }).click({ timeout: 30_000 });
  await expect(
    page.getByText("Stop this knowledge build? You can rebuild afterwards."),
  ).toBeVisible();
  await page.getByRole("button", { name: "Stop build" }).click();
  await expect(page.getByRole("button", { name: "Stopping the knowledge build" })).toHaveText(
    "Stopping…",
  );
  expect(cancels).toHaveLength(1);
  expect(cancels[0]).toMatch(/^[0-9a-f-]{36}$/);
});
