import { auditPage } from "./accessibility";
import { expect, test, type Page, type Route } from "@playwright/test";

const project = "0190f3a2-7b1c-7d4e-8f00-000000000001";
const workflow = "0190f3a2-7b1c-7d4e-8f00-0000000000c1";
const runId = "0190f3a2-7b1c-7d4e-8f00-00000000000a";
const prefix = `/projects/${project}/workflows/${workflow}`;
const hash = "a".repeat(64);
const version = {
  id: "v1",
  workflow_id: workflow,
  version: "1.0.1",
  sow_version_id: "s1",
  workflow_manifest_id: "m1",
  frozen_at: "2026-12-01T00:00:00Z",
  superseded: false,
  change_reason: "Approved release",
};
const run = (state: string) => ({
  id: runId,
  state,
  type: "ExportVersion",
  subject_type: "project",
  subject_id: project,
  current_stage: "export",
  last_error: null,
  started_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
  temporal_workflow_id: "export-fixture",
  temporal_run_id: "fixture",
});
const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

async function open(page: Page, baseURL: string, failStatus = false) {
  let ready = false;
  let reads = 0;
  const commands: string[] = [];
  await page.context().addCookies([{ name: "sbam_dev_roles", value: "sbam-fde", url: baseURL }]);
  await page.route("**/api/proxy/api/v1/**", async (route) => {
    const p = new URL(route.request().url()).pathname.replace("/api/proxy/api/v1", "");
    if (p === `/projects/${project}/pipeline`)
      return json(route, { state: "WORKFLOW_CREATED", steps: [], counts: {} });
    if (p === `/projects/${project}/documents`)
      return json(route, { items: [], next_cursor: null });
    if (p === `/projects/${project}/knowledge`) return json(route, { versions: [] });
    if (p === `/projects/${project}/sow`)
      return json(route, { sow_id: "s1", current: null, approved: null, etag: "e" });
    if (p === `/projects/${project}/workflows`)
      return json(route, {
        items: [
          { id: workflow, name: "Onboarding", state: "FROZEN", created_at: "2026-12-01T00:00:00Z" },
        ],
      });
    if (p === `${prefix}/certification`)
      return json(route, {
        workflow_id: workflow,
        version: "1.0.1",
        root: {
          id: workflow,
          kind: "WORKFLOW",
          name: "Onboarding",
          state: "FROZEN",
          certified: true,
          children: [],
          pending: [],
          content_sha256: hash,
        },
      });
    if (p === `${prefix}/versions`) return json(route, { items: [version] });
    if (p === `${prefix}/versions/1.0.1`)
      return json(route, {
        version,
        skills: [],
        lineage: {
          documents: [],
          knowledge_version: 3,
          sow_version: 2,
          sow_version_id: "s1",
          manifest_sha256: hash,
          export: ready ? { storage_key: "fixture/export.zip", sha256: hash, size: 256 } : null,
        },
      });
    if (p === `${prefix}/versions/1.0.1/export`) {
      if (route.request().method() === "POST") {
        commands.push(route.request().headers()["idempotency-key"]!);
        return json(route, { run: run("RUNNING"), workflow_id: workflow, version: "1.0.1" }, 202);
      }
      return route.fulfill({
        contentType: "application/zip",
        headers: { "content-disposition": 'attachment; filename="onboarding-1.0.1.zip"' },
        body: "fixture zip",
      });
    }
    if (p === `/projects/${project}/runs/${runId}`) {
      reads++;
      if (failStatus && reads === 1)
        return json(
          route,
          { title: "Temporarily unavailable", detail: "Try again", status: 503 },
          503,
        );
      // Keep the accepted state visible long enough to check duplicate submission behavior.
      if (!failStatus && reads === 1) return json(route, run("RUNNING"));
      ready = true;
      return json(route, run("COMPLETED"));
    }
    return json(route, { title: "Not found", status: 404 }, 404);
  });
  await page.goto(`/projects/${project}/workbench#/validation/versions`);
  await expect(page.getByRole("button", { name: "Export", exact: true })).toBeVisible();
  const tour = page.getByRole("button", { name: "Got it", exact: true });
  if (await tour.isVisible()) await tour.click();
  return commands;
}

for (const width of [1280, 390]) {
  test(`export job completes and offers a native download at ${width}px`, async ({
    page,
    baseURL,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const commands = await open(page, baseURL!);
    const button = page.getByRole("button", { name: "Export", exact: true });
    await button.click();
    await expect(
      page.getByRole("status").filter({ hasText: "Preparing your download" }),
    ).toBeVisible();
    await expect(button).toBeDisabled();
    expect(commands).toHaveLength(1);
    const link = page.getByRole("link", { name: "Download", exact: true });
    await expect(link).toBeVisible();
    await expect(button).toHaveCount(0);
    const downloadEvent = page.waitForEvent("download");
    await link.click();
    expect((await downloadEvent).suggestedFilename()).toBe("onboarding-1.0.1.zip");
    if (width === 390) {
      const table = page.getByRole("region", { name: "Frozen versions", exact: true });
      await table.focus();
      await page.keyboard.press("ArrowRight");
      await expect.poll(() => table.evaluate((element) => element.scrollLeft)).toBeGreaterThan(0);
      await table.evaluate((element) => {
        element.scrollLeft = 0;
      });
    }
    if (width === 1280) {
      const divider = page.getByRole("separator", { name: "Resize nav and assistant panes" });
      const before = Number(await divider.getAttribute("aria-valuenow"));
      await divider.focus();
      await divider.press("ArrowRight");
      await expect(divider).toHaveAttribute("aria-valuenow", String(before + 1));
      await divider.press("ArrowLeft");
      await expect(divider).toHaveAttribute("aria-valuenow", String(before));
    }
    expect(errors).toEqual([]);
    await auditPage(page, test.info(), "frontend-exports-1");
    await page.screenshot({ path: info.outputPath(`export-ready-${width}.png`), fullPage: true });
  });
}

test("status recovery reads the accepted job without creating another export", async ({
  page,
  baseURL,
}) => {
  const commands = await open(page, baseURL!, true);
  await page.getByRole("button", { name: "Export", exact: true }).click();
  await expect(page.getByText("Could not check export status.")).toBeVisible();
  await page.getByRole("button", { name: "Retry status", exact: true }).click();
  await expect(page.getByRole("link", { name: "Download", exact: true })).toBeVisible();
  expect(commands).toHaveLength(1);
});
