import { auditPage } from "./accessibility";
import { expect, test } from "@playwright/test";

import { fakeMasters, json, signInAs } from "./admin-masters-fake";

const scanId = "0190f3a2-7b1c-7d4e-8f00-0000000005c1";
const masterDoc = {
  id: "0190f3a2-7b1c-7d4e-8f00-00000000d001",
  project_id: null,
  title: "certification.png",
  filetype_row_label: "Filetype #31",
  intent_class: "Evidence / media",
  master_type: "ORGANIZATION",
  master_entry_id: null,
  route_source: "DEFAULT_BY_FILETYPE",
  sha256: `sha256:${"b".repeat(64)}`,
  size: 2048,
  scan_status: "CLEAN",
  parse_status: "PARSED",
  created_at: "2026-11-23T10:00:00Z",
};

for (const width of [1280, 390]) {
  test(`accepted document status recovery and reviewed route versions at ${width}px`, async ({
    page,
    baseURL,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await signInAs(page, "sbam-admin", baseURL!);
    await fakeMasters(page);
    let posts = 0,
      polls = 0,
      reads = 0,
      patches = 0;
    let completed = false;
    await page.route("**/api/proxy/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace("/api/proxy/api/v1", "");
      if (path === "/admin/master-documents" && request.method() === "POST") {
        posts++;
        expect(request.headers()["idempotency-key"]).toBeTruthy();
        return json(route, { scan_id: scanId, state: "QUEUED", kind: "DOCUMENT", run: {} }, 202);
      }
      if (path === `/admin/masters/scans/${scanId}`) {
        polls++;
        if (polls === 1)
          return json(route, { status: 503, detail: "Status temporarily unavailable" }, 503);
        completed = true;
        return json(route, { scan_id: scanId, state: "DONE", document: masterDoc, created: true });
      }
      if (path === "/admin/master-documents")
        return json(route, { items: completed ? [masterDoc] : [] });
      if (path === `/admin/master-documents/${masterDoc.id}`) {
        if (request.method() === "GET") {
          reads++;
          return json(
            route,
            { ...masterDoc, master_type: reads === 1 ? "ORGANIZATION" : "RULES" },
            200,
            { etag: reads === 1 ? '"4"' : '"5"' },
          );
        }
        if (request.method() === "PATCH") {
          patches++;
          expect(request.headers()["if-match"]).toBe(patches === 1 ? '"4"' : '"5"');
          if (patches === 1) return json(route, { status: 412, detail: "Changed elsewhere" }, 412);
          expect(request.postDataJSON().master_type).toBe("RULES");
          return json(route, { ...masterDoc, master_type: "RULES" }, 200, { etag: '"6"' });
        }
      }
      return route.fallback();
    });
    await page.goto("/admin/masters/tenant/documents");
    await expect(page.getByText(/No master documents yet/)).toBeVisible();
    if (width === 390) {
      const filters = page.getByRole("region", { name: "Filter master documents" });
      await filters.focus();
      await page.keyboard.press("ArrowRight");
      await expect.poll(() => filters.evaluate((element) => element.scrollLeft)).toBeGreaterThan(0);
    }
    await page.locator('input[type="file"]').setInputFiles({
      name: masterDoc.title,
      mimeType: "image/png",
      buffer: Buffer.from("fixture image"),
    });
    const retry = page.getByRole("button", { name: "Check scan for certification.png" });
    await expect(retry).toBeVisible();
    await expect(page.getByText(`Operation: ${scanId}`)).toBeVisible();
    await retry.scrollIntoViewIfNeeded();
    expect(
      await page
        .locator(".masters-document-drop")
        .evaluate((element) => element.getBoundingClientRect().height),
    ).toBeLessThan(320);
    await auditPage(page, test.info(), "frontend-documents-recovery-1");
    await page.screenshot({
      animations: "disabled",
      path: info.outputPath(`document-recovery-${width}.png`),
      fullPage: true,
    });
    await retry.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByText("Routed to Organization (Evidence / media)")).toBeVisible();
    expect(posts).toBe(1);
    expect(polls).toBe(2);
    const table = page.getByRole("region", { name: "Master documents table" });
    await table.focus();
    await page.keyboard.press("ArrowRight");
    await expect.poll(() => table.evaluate((element) => element.scrollLeft)).toBeGreaterThan(0);
    await page.getByRole("button", { name: "Change route of certification.png" }).click();
    const master = page.getByRole("combobox", { name: "Master for certification.png" });
    await expect(master).toBeEnabled();
    await master.focus();
    await page.keyboard.press("ArrowDown");
    await page.locator(".ant-select-dropdown").getByText("Skills", { exact: true }).click();
    await page.getByRole("button", { name: "Save route", exact: true }).click();
    await expect(page.getByText(/Your choices are preserved/)).toBeVisible();
    await expect(page.getByRole("button", { name: "Save route", exact: true })).toBeDisabled();
    expect(reads).toBe(1);
    await expect(
      page
        .getByRole("form", { name: "Route for certification.png" })
        .locator(".ant-select")
        .first(),
    ).toContainText("Skills");
    await page.getByText(/Your choices are preserved/).scrollIntoViewIfNeeded();
    await auditPage(page, test.info(), "frontend-documents-recovery-2");
    await page.screenshot({
      animations: "disabled",
      path: info.outputPath(`document-route-stale-${width}.png`),
      fullPage: true,
    });
    await page.getByRole("button", { name: "Reload route", exact: true }).click();
    await expect(master).toBeEnabled();
    await expect(
      page
        .getByRole("form", { name: "Route for certification.png" })
        .locator(".ant-select")
        .first(),
    ).toContainText("Rules");
    const save = page.getByRole("button", { name: "Save route", exact: true });
    await save.focus();
    await page.keyboard.press("Enter");
    await expect(
      page.getByRole("button", { name: "Change route of certification.png" }),
    ).toBeVisible();
    await expect(
      page.getByRole("dialog", { name: "Change route of certification.png" }),
    ).not.toBeVisible();
    await expect(
      page.getByRole("button", { name: "Change route of certification.png" }),
    ).toBeFocused();
    expect(patches).toBe(2);
    expect(reads).toBe(2);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
  });
}
