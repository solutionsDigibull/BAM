import { auditPage } from "./accessibility";
import { expect, test } from "@playwright/test";

const id = "0190f3a2-7b1c-7d4e-8f00-000000000001";
const project = {
  id,
  tenant_id: "0190f3a2-7b1c-7d4e-8f00-0000000000aa",
  name: "Fixture project",
  client_name: "Example company",
  description: null,
  context_notes: null,
  status: "ACTIVE",
  pipeline_state: "IDLE",
  row_version: 1,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
};
const caps = {
  sub_skill_tokens: 200000,
  workflow_tokens: 2000000,
  knowledge_tokens: 30000000,
  first_alert_pct: 50,
  second_alert_pct: 80,
};

for (const width of [1280, 390]) {
  test(`Admin token limits recover and preserve a stale draft at ${width}px`, async ({
    page,
    baseURL,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await page
      .context()
      .addCookies([{ name: "sbam_dev_roles", value: "sbam-admin", url: baseURL! }]);
    let available = false;
    let reads = 0;
    const writes: { headers: Record<string, string>; body: unknown }[] = [];
    let release: () => void = () => {};
    const pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route("**/api/proxy/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace("/api/proxy/api/v1", "");
      const json = (body: unknown, status = 200, headers = {}) =>
        route.fulfill({
          status,
          contentType: "application/json",
          headers,
          body: JSON.stringify(body),
        });
      if (path === "/admin/projects") return json({ items: [project], next_cursor: null });
      if (path === `/admin/projects/${id}/token-caps`) {
        if (request.method() === "GET") {
          if (!available) return json({ status: 503, detail: "Temporarily unavailable" }, 503);
          const version = ++reads === 1 ? 0 : 2;
          return json(
            {
              caps: { ...caps, workflow_tokens: version ? 4000000 : 2000000 },
              row_version: version,
              is_default: version === 0,
            },
            200,
            { etag: `"${version}"` },
          );
        }
        writes.push({ headers: request.headers(), body: request.postDataJSON() });
        if (writes.length === 1)
          return json({ status: 503, detail: "Temporary save failure" }, 503);
        if (writes.length === 2) return json({ status: 412, detail: "Changed" }, 412);
        await pending;
        return json({ caps: request.postDataJSON(), row_version: 3, is_default: false }, 200, {
          etag: '"3"',
        });
      }
      return json({ items: [], next_cursor: null });
    });
    await page.goto("/admin/projects");
    const trigger = page.getByRole("button", { name: "Token limits of Fixture project" });
    await trigger.click();
    const drawer = page.getByRole("dialog", { name: "Token limits - Fixture project" });
    const retry = drawer.getByRole("button", { name: "Retry loading limits" });
    await expect(retry).toBeVisible();
    available = true;
    await retry.click();
    const subskill = drawer.getByLabel("Sub-Skill token limit", { exact: true });
    const workflow = drawer.getByLabel("Workflow token limit", { exact: true });
    await expect(subskill).toBeFocused();
    await subskill.fill("3000000");
    await drawer.getByRole("button", { name: "Save token limits", exact: true }).click();
    await expect(
      drawer.getByText("The Sub-Skill limit must not exceed the Workflow limit."),
    ).toBeVisible();
    await expect(subskill).toBeFocused();
    expect(writes).toHaveLength(0);
    await subskill.fill("200000");
    await workflow.fill("3000000");
    await workflow.press("Enter");
    await expect(drawer.getByText("Temporary save failure")).toBeVisible();
    await expect(workflow).toHaveValue("3000000");
    await drawer.getByRole("button", { name: "Save token limits", exact: true }).click();
    await drawer.getByRole("button", { name: "Compare latest settings", exact: true }).click();
    await expect(drawer.getByText("4,000,000", { exact: true })).toBeVisible();
    await expect(workflow).toHaveValue("3000000");
    await expect(subskill).toBeFocused();
    await auditPage(page, test.info(), "frontend-token-caps-1");
    await page.screenshot({
      path: info.outputPath(`token-caps-compare-${width}.png`),
      fullPage: true,
    });
    await drawer.getByRole("button", { name: "Save token limits", exact: true }).click();
    await expect(
      drawer.getByRole("button", { name: "Save token limits", exact: true }),
    ).toBeDisabled();
    await expect(drawer.getByRole("button", { name: "Close", exact: true })).toHaveCount(0);
    expect(writes).toHaveLength(3);
    expect(writes[0]!.headers["if-match"]).toBe('"0"');
    expect(writes[1]!.headers["idempotency-key"]).toBe(writes[0]!.headers["idempotency-key"]);
    expect(writes[2]!.headers["if-match"]).toBe('"2"');
    expect(writes[2]!.headers["idempotency-key"]).not.toBe(writes[0]!.headers["idempotency-key"]);
    release();
    await expect(drawer).toBeHidden();
    await expect(page.getByText("Project token limits saved", { exact: true })).toBeVisible();
    await expect(trigger).toBeFocused();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
  });
}
