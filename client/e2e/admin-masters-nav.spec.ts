import { mkdirSync } from "node:fs";
import { join } from "node:path";

import { expect, test } from "@playwright/test";

import { fakeMasters, json, signInAs } from "./admin-masters-fake";

// #972 PR 2: the Admin Masters tree, opt-in screenshots for the side-by-side review. Set E2E_SHOTS to a folder.

const PROJECT = {
  id: "0190f3a2-7b1c-7d4e-8f00-000000000001",
  tenant_id: "0190f3a2-7b1c-7d4e-8f00-0000000000aa",
  name: "Alpha RFQ",
  client_name: "Zeta Corp",
  description: null,
  context_notes: null,
  status: "ACTIVE",
  pipeline_state: "IDLE",
  row_version: 1,
  created_at: "2026-10-14T10:00:00Z",
  updated_at: "2026-10-15T10:00:00Z",
};
const ARCHIVED = {
  ...PROJECT,
  id: PROJECT.id.replace(/1$/, "2"),
  name: "Old pilot",
  status: "ARCHIVED",
};
const SLUGS = ["organization", "rules", "skills", "tools", "documents"] as const;

test("mui_9 screenshots: home, the Masters tree, every master and an ⓘ, light and dark at 1440 and 390 (only with E2E_SHOTS)", async ({
  page,
  baseURL,
}) => {
  const dir = process.env.E2E_SHOTS;
  test.skip(!dir, "E2E_SHOTS names the folder");
  test.setTimeout(900_000); // 4 passes of 14 views; next dev compiles each route on first visit
  mkdirSync(dir!, { recursive: true });
  await signInAs(page, "sbam-admin", baseURL!);
  await fakeMasters(page);
  // Registered later, so it answers the project calls before the masters fake does.
  await page.route("**/api/proxy/api/v1/admin/projects**", (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith("/admin/projects")) return json(route, { items: [PROJECT, ARCHIVED] });
    return json(route, path.endsWith(PROJECT.id) ? PROJECT : ARCHIVED);
  });

  const shot = async (name: string) => {
    await page.waitForTimeout(500); // the grid and the pills settle
    await page.screenshot({ path: join(dir!, `${name}.png`) });
  };
  for (const theme of ["light", "dark"] as const)
    for (const width of [1440, 390]) {
      const tag = `${theme}-${width}`;
      await page.addInitScript(
        ([k, v]) => window.localStorage.setItem(k!, v!),
        ["sbam-admin-theme", theme],
      );
      await page.setViewportSize({ width, height: 900 });
      // Admin Masters opens straight on the tenant Organisations (#1354): no projects home
      await page.goto("/admin/masters");
      await expect(page).toHaveURL(/\/admin\/masters\/tenant\/organization$/, { timeout: 45_000 });
      await shot(`home-${tag}`);

      for (const [scope, base] of [
        ["tenant", "/admin/masters/tenant"],
        ["project", `/admin/masters/projects/${PROJECT.id}`],
      ] as const) {
        for (const slug of SLUGS) {
          await page.goto(`${base}/${slug}`);
          await expect(page.locator(".ph-head")).toBeVisible({ timeout: 45_000 });
          await shot(`${scope}-${slug}-${tag}`);
        }
        // On a phone the tree is in the NAVIGATE drawer.
        if (width < 640) await page.getByRole("button", { name: "Open navigation" }).click();
        const tree = page.getByRole("navigation", { name: "Masters" });
        await expect(tree).toBeVisible();
        await shot(`${scope}-tree-${tag}`);
        await tree.getByRole("button", { name: "Information about Skills" }).click();
        await expect(page.getByRole("region", { name: "Skills information" })).toBeVisible();
        await shot(`${scope}-info-${tag}`);
      }
    }
});
