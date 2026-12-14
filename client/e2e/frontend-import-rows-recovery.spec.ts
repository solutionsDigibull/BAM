import { expect, test } from "@playwright/test";

import { auditPage } from "./accessibility";
import { fakeMasters, json, signInAs } from "./admin-masters-fake";

for (const width of [1280, 390]) {
  test(`selected import rows require a fresh check and recover at ${width}px`, async ({
    page,
    baseURL,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await signInAs(page, "sbam-admin", baseURL!);
    await fakeMasters(page);
    const requests: { mode: string; rows: { skill: string }[] }[] = [];
    let writes = 0;
    await page.route("**/api/proxy/api/v1/admin/masters/**", async (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith("/parse"))
        return json(route, {
          file_name: "skills.csv",
          file_format: "csv",
          warnings: [],
          sheets: [
            {
              name: "Skills",
              headers: ["Skill"],
              rows: [{ Skill: "Intake" }, { Skill: "Quote" }],
              row_count: 2,
              truncated: false,
            },
          ],
        });
      if (path.endsWith("/SKILLS/bulk")) {
        const body = route.request().postDataJSON();
        requests.push(body);
        if (body.mode === "upsert" && ++writes === 1)
          return json(route, { status: 503, detail: "Import temporarily unavailable" }, 503);
        return json(route, {
          master_type: "SKILLS",
          mode: body.mode,
          applied: body.mode === "upsert",
          created: ["SK-01"],
          skipped_exact: 0,
          conflicts: [],
          errors: [],
        });
      }
      return route.fallback();
    });
    await page.goto("/admin/masters/tenant/skills");
    await page.getByRole("button", { name: "Import", exact: true }).click();
    const dialog = page.getByRole("dialog", { name: "Import skills", exact: true });
    await dialog
      .getByLabel("File to import")
      .setInputFiles({
        name: "skills.csv",
        mimeType: "text/csv",
        buffer: Buffer.from("Skill\nIntake\nQuote"),
      });
    await dialog.getByRole("button", { name: "Import 2 selected" }).click();
    await expect(dialog.getByRole("button", { name: "Confirm import" })).toBeEnabled();
    await dialog.getByRole("checkbox", { name: "Intake", exact: true }).uncheck();
    await expect(dialog.getByRole("button", { name: "Confirm import" })).toHaveCount(0);
    await dialog.getByRole("button", { name: "Import 1 selected" }).click();
    await dialog.getByRole("button", { name: "Confirm import" }).click();
    await expect(dialog.getByText("Import temporarily unavailable")).toBeVisible();
    const retry = dialog.getByRole("button", { name: "Retry import", exact: true });
    await expect(retry).toBeEnabled();
    await auditPage(page, info, "import-rows-recovery");
    await page.screenshot({
      path: info.outputPath(`import-rows-retry-${width}.png`),
      fullPage: true,
    });
    await retry.focus();
    await page.keyboard.press("Enter");
    await expect(dialog.getByText(/Imported: 1 new/)).toBeVisible();
    expect(requests.map((request) => request.mode)).toEqual([
      "validate-only",
      "validate-only",
      "upsert",
      "upsert",
    ]);
    expect(
      requests
        .slice(1)
        .every((request) => request.rows.length === 1 && request.rows[0]!.skill === "Quote"),
    ).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
  });
}
