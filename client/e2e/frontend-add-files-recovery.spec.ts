import { expect, test } from "@playwright/test";

import { auditPage } from "./accessibility";
import { fakeMasters, json, signInAs } from "./admin-masters-fake";

for (const width of [1280, 390]) {
  test(`multi-file scan and partial import recover at ${width}px`, async ({
    page,
    baseURL,
  }, info) => {
    await page.setViewportSize({ width, height: 900 });
    await signInAs(page, "sbam-admin", baseURL!);
    await fakeMasters(page);
    const scanId = "0190f3a2-7b1c-7d4e-8f00-0000000005c1";
    let uploads = 0,
      polls = 0;
    const writes: string[] = [];
    await page.route("**/api/proxy/api/v1/**", async (route) => {
      const request = route.request();
      const path = new URL(request.url()).pathname.replace("/api/proxy/api/v1", "");
      if (path === "/admin/master-documents" && request.method() === "POST") {
        uploads++;
        expect(request.headers()["idempotency-key"]).toBeTruthy();
        return json(route, { scan_id: scanId, kind: "DOCUMENT", state: "QUEUED", run: {} }, 202);
      }
      if (path === `/admin/masters/scans/${scanId}`) {
        polls++;
        return polls === 1
          ? json(route, { status: 503, detail: "Status temporarily unavailable" }, 503)
          : json(route, { scan_id: scanId, state: "DONE", document: { master_type: "SKILLS" } });
      }
      if (path === "/admin/masters/parse")
        return json(route, {
          file_name: "skills.xlsx",
          file_format: "xlsx",
          warnings: [],
          sheets: ["First", "Second"].map((name) => ({
            name,
            headers: ["Skill"],
            rows: [{ Skill: name }],
            row_count: 1,
            truncated: false,
          })),
        });
      if (path === "/admin/masters/SKILLS/bulk") {
        const body = request.postDataJSON();
        if (body.mode === "upsert") {
          writes.push(body.rows[0].skill);
          if (body.rows[0].skill === "Second" && writes.filter((s) => s === "Second").length === 1)
            return json(
              route,
              { status: 503, detail: "Second table temporarily unavailable" },
              503,
            );
        }
        return json(route, {
          master_type: "SKILLS",
          mode: body.mode,
          applied: body.mode === "upsert",
          created: [body.rows[0].skill],
          skipped_exact: 0,
          conflicts: [],
          errors: [],
        });
      }
      return route.fallback();
    });
    await page.goto("/admin/masters/tenant/skills");
    if (width === 390) await page.getByRole("button", { name: "Open navigation" }).click();
    await page
      .getByRole("navigation", { name: "Masters" })
      .getByRole("button", { name: "Add files", exact: true })
      .click();
    const dialog = page.getByRole("dialog", { name: "Add files", exact: true });
    await dialog.getByLabel(/Choose files/).setInputFiles([
      { name: "evidence.png", mimeType: "image/png", buffer: Buffer.from("fixture") },
      {
        name: "skills.xlsx",
        mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        buffer: Buffer.from("fixture"),
      },
    ]);
    await dialog.getByRole("button", { name: "Next", exact: true }).click();
    await dialog.getByRole("button", { name: "Allow and fetch 2 files" }).click();
    await expect(dialog.getByText(scanId)).toBeVisible();
    await dialog.getByRole("button", { name: "Retry incomplete files" }).click();
    await expect(dialog.getByText(/Uploaded · routed to SKILLS/)).toBeVisible();
    expect(uploads).toBe(1);
    expect(polls).toBe(2);
    await dialog.getByRole("button", { name: "Review the mapping" }).click();
    await dialog.getByRole("button", { name: "Check 2 tables" }).click();
    const confirm = dialog.getByRole("button", { name: "Confirm import" });
    await expect(confirm).toBeEnabled();
    await confirm.click();
    await expect(dialog.getByText("Second table temporarily unavailable")).toBeVisible();
    await expect(dialog.getByText(/Imported: 1 new/)).toHaveCount(1);
    const retry = dialog.getByRole("button", { name: "Retry incomplete imports" });
    await expect(retry).toBeEnabled();
    await dialog.getByText("Second table temporarily unavailable").scrollIntoViewIfNeeded();
    const bounds = await retry.boundingBox();
    expect(bounds).not.toBeNull();
    expect(bounds!.x).toBeGreaterThanOrEqual(0);
    expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(900);
    expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(width);
    await auditPage(page, info, "multi-file-partial");
    await page.screenshot({ path: info.outputPath(`partial-import-${width}.png`), fullPage: true });
    await retry.click();
    await expect(dialog.getByText(/Imported: 1 new/)).toHaveCount(2);
    expect(writes).toEqual(["First", "Second", "Second"]);
    await expect(dialog.getByText("Second table temporarily unavailable")).toHaveCount(0);
    await expect(dialog.getByRole("button", { name: "Close", exact: true }).last()).toBeEnabled();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
  });
}
