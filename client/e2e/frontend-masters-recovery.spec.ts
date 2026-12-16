import { expect, test } from "@playwright/test";
import { fakeMasters, json, signInAs } from "./admin-masters-fake";

const scanId = "0190f3a2-7b1c-7d4e-8f00-0000000005c1";
const applyId = "0190f3a2-7b1c-7d4e-8f00-0000000005c2";
const workbook = {
  name: "masters.xlsx",
  mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  buffer: Buffer.from("PK fixture workbook"),
};
const report = (applied = false) => ({
  mode: applied ? "upsert" : "validate-only",
  applied,
  sha256: "a".repeat(64),
  tabs: [{ name: "Rules", created: 1, updated: 0, unchanged: 0, missing: 0, errors: [] }],
  stable_ids: ["RULE-BOM"],
  statuses: { PROPOSED: 1 },
});

for (const width of [1280, 390]) {
  test(`masters resumes an accepted scan and guards apply at ${width}px`, async ({
    page,
    baseURL,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await signInAs(page, "sbam-admin", baseURL!);
    await fakeMasters(page);
    let posts = 0;
    let reads = 0;
    let release = false;
    await page.route("**/api/proxy/api/v1/**", (route) => {
      const path = new URL(route.request().url()).pathname.replace("/api/proxy/api/v1", "");
      if (path === "/admin/masters/import") {
        posts++;
        return json(
          route,
          { scan_id: posts === 1 ? scanId : applyId, state: "QUEUED", kind: "IMPORT", run: {} },
          202,
        );
      }
      if (path === `/admin/masters/scans/${scanId}`) {
        reads++;
        return reads === 1
          ? json(
              route,
              { title: "Status unavailable", detail: "Please try again", status: 503 },
              503,
            )
          : json(route, {
              scan_id: scanId,
              state: "DONE",
              kind: "IMPORT",
              import_report: report(),
            });
      }
      if (path === `/admin/masters/scans/${applyId}`)
        return json(route, {
          scan_id: applyId,
          state: release ? "DONE" : "RUNNING",
          kind: "IMPORT",
          import_report: release ? report(true) : null,
        });
      return route.fallback();
    });
    await page.goto("/admin/masters/tenant/rules");
    await page.getByRole("button", { name: "Import workbook" }).click();
    const dialog = page.getByRole("dialog", { name: "Import the masters workbook" });
    await dialog.locator('input[type="file"]').setInputFiles(workbook);
    await dialog.getByRole("button", { name: "Validate", exact: true }).click();
    await expect(dialog.getByText(scanId, { exact: true })).toBeVisible();
    await expect(dialog.getByText("Please try again")).toBeVisible();
    await dialog.getByRole("button", { name: "Retry status", exact: true }).click();
    await expect(dialog.getByText(/The workbook is valid/)).toBeVisible();
    expect(posts).toBe(1);
    await dialog.getByRole("button", { name: "Apply", exact: true }).click();
    await expect(dialog.getByRole("button", { name: "Cancel", exact: true })).toBeDisabled();
    await expect(dialog.getByRole("button", { name: "Choose another file" })).toBeDisabled();
    await expect(dialog.getByRole("button", { name: "Apply", exact: true })).toBeDisabled();
    await expect(dialog.getByText(applyId, { exact: true })).toBeVisible();
    if (width === 390) {
      const preview = dialog.getByRole("region", { name: "Workbook preview" });
      await preview.focus();
      await page.keyboard.press("ArrowRight");
      await expect.poll(() => preview.evaluate((element) => element.scrollLeft)).toBeGreaterThan(0);
      await preview.evaluate((element) => {
        element.scrollLeft = 0;
      });
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
      ).toBe(true);
    }
    await page.screenshot({
      path: info.outputPath(`masters-pending-${width}.png`),
      fullPage: true,
    });
    release = true;
    await expect(dialog).toBeHidden();
    await expect(page.getByText("Imported: 1 created, 0 updated")).toBeVisible();
    expect(posts).toBe(2);
  });
}

test("masters fresh authentication and expired sessions have distinct recovery", async ({
  page,
  baseURL,
}, info) => {
  await signInAs(page, "sbam-admin", baseURL!);
  await fakeMasters(page);
  let challenge = true;
  await page.route("**/api/proxy/api/v1/admin/masters/import", (route) =>
    json(
      route,
      { title: "Authentication required", status: 401 },
      401,
      challenge
        ? { "www-authenticate": 'Bearer error="insufficient_user_authentication", acr_values="2"' }
        : {},
    ),
  );
  await page.goto("/admin/masters/tenant/rules");
  const start = async () => {
    await page.getByRole("button", { name: "Import workbook" }).click();
    const dialog = page.getByRole("dialog", { name: "Import the masters workbook" });
    await dialog.locator('input[type="file"]').setInputFiles(workbook);
    await dialog.getByRole("button", { name: "Validate", exact: true }).click();
    return dialog;
  };
  let dialog = await start();
  await expect(dialog.getByRole("button", { name: "Verify sign-in", exact: true })).toBeVisible();
  await page.screenshot({ path: info.outputPath("masters-verify.png"), fullPage: true });
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  challenge = false;
  dialog = await start();
  await expect(dialog.getByRole("link", { name: "Sign in again", exact: true })).toHaveAttribute(
    "href",
    "/api/session/end",
  );
  await expect(dialog.getByRole("button", { name: "Verify sign-in", exact: true })).toHaveCount(0);
});
