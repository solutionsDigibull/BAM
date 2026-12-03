import { mkdirSync } from "node:fs";
import { join } from "node:path";

import { expect, test, type Page } from "@playwright/test";

import { fakeMasters, pageOverflow, seedRows, signInAs } from "./admin-masters-fake";

// The Rules workspace (#1354, after the BuLLM Masters prototype) with the API faked at the proxy:
// Draft / Active / Retired / All chips, Family › Category groups, search, the rule editor and right-click
// Add rule. Screenshots: set E2E_SHOTS to a folder to also write the light / dark / 390 px set.

test.use({ actionTimeout: 15_000 });
test.beforeEach(async ({ page, baseURL }) => {
  await signInAs(page, "sbam-admin", baseURL!);
});

/** RULE-1 is a draft, RULE-2 is active. */
const rulesFixture = () => {
  const rows = seedRows();
  rows.find((r) => r.stable_id === "RULE-2")!.status = "APPROVED";
  return rows;
};

/** Opens the Rules page; the first visit compiles the route under next dev. */
const openRules = async (page: Page) => {
  await page.goto("/admin/masters/tenant/rules");
  const grid = page.getByRole("table", { name: "Rules" });
  await expect(grid).toBeVisible({ timeout: 45_000 });
  return grid;
};
const chip = (page: Page, name: RegExp) =>
  page.getByRole("group", { name: "Rule status" }).getByRole("button", { name });

test("1354 the status chips: Active first, then Draft and All; rows in Family › Category groups", async ({
  page,
}) => {
  await fakeMasters(page, { rows: rulesFixture() });
  const grid = await openRules(page);
  await expect(chip(page, /^Active/)).toHaveAttribute("aria-pressed", "true");
  await expect(grid.getByRole("button", { name: "RULE-2" })).toBeVisible();
  await expect(grid.getByRole("button", { name: "RULE-1" })).toHaveCount(0);
  await chip(page, /^Draft/).click();
  await expect(grid.getByRole("button", { name: "RULE-1" })).toBeVisible();
  await expect(grid.getByRole("button", { name: "RULE-2" })).toHaveCount(0);
  await chip(page, /^All/).click();
  await expect(grid.getByRole("button", { name: /Validation\s+2 rules/ })).toBeVisible();
  await grid.getByRole("button", { name: /Validation\s+2 rules/ }).click(); // collapse the family
  await expect(grid.getByRole("button", { name: "RULE-1" })).toHaveCount(0);
  await page.getByRole("button", { name: "Expand all" }).click();
  await expect(grid.getByRole("button", { name: "RULE-1" })).toBeVisible();
});

test("1354 search narrows the rules", async ({ page }) => {
  await fakeMasters(page, { rows: rulesFixture() });
  const grid = await openRules(page);
  await chip(page, /^All/).click();
  await page.getByLabel("Search rules").fill("margin");
  await expect(grid.getByRole("button", { name: "RULE-2" })).toBeVisible();
  await expect(grid.getByRole("button", { name: "RULE-1" })).toHaveCount(0);
});

test("mui5_t14 the editor saves system and micro prompts as a new version with If-Match", async ({
  page,
}) => {
  const { rows, log } = await fakeMasters(page, { rows: rulesFixture() });
  const grid = await openRules(page);
  await chip(page, /^Draft/).click();
  await grid.getByRole("button", { name: "RULE-1" }).click();
  const drawer = page.getByRole("dialog");
  await drawer.getByRole("tab", { name: "Prompts" }).click();
  await drawer.getByLabel("System prompt").fill("Be very exact");
  await drawer.getByRole("button", { name: /Add micro prompt/ }).click();
  await drawer.getByLabel("Micro prompt 2 name").fill("m2");
  await drawer.getByLabel("Micro prompt 2 text").fill("verify");
  await drawer.getByRole("button", { name: "Save new version" }).click();
  await expect(page.getByText("Saved RULES #RULE-1 (version 2)")).toBeVisible();
  const post = log.find((l) => l.method === "POST")!;
  expect(post.path).toBe(
    `/admin/masters/RULES/${rows.find((r) => r.stable_id === "RULE-1")!.id}/versions`,
  );
  expect(post.ifMatch).toBe('"1"');
  const saved = rows.find((r) => r.stable_id === "RULE-1")!.payload;
  expect(saved.prompts).toEqual({
    system: "Be very exact",
    micro: [
      { name: "m1", text: "check" },
      { name: "m2", text: "verify" },
    ],
  });
  expect(saved.rule_id).toBe("RULE-1"); // the rest of the row is kept
});

test("mui5_t15 right-click Add rule creates a rule with its id from the server", async ({
  page,
}) => {
  const { rows } = await fakeMasters(page, { rows: rulesFixture() });
  const grid = await openRules(page);
  await grid.click({ button: "right" });
  await page.getByRole("menuitem", { name: "Add rule" }).click();
  const drawer = page.getByRole("dialog");
  await drawer.getByLabel("Rule / Type / Description").fill("New. Validation: x");
  await drawer.getByRole("button", { name: "Create" }).click();
  await expect(page.getByText(/Created RULES/)).toBeVisible();
  expect(rows.filter((r) => r.master_type === "RULES")).toHaveLength(3);
});

test("mui5_t16 a list failure shows the problem detail", async ({ page }) => {
  await fakeMasters(page, { error: true });
  await page.goto("/admin/masters/tenant/rules");
  await expect(page.getByText(/The database is down/).first()).toBeVisible({ timeout: 45_000 });
});

test("mui5_t17 an FDE gets Forbidden and no masters request", async ({ page, baseURL }) => {
  await signInAs(page, "sbam-fde", baseURL!);
  const apiCalls: string[] = [];
  page.on("request", (r) => r.url().includes("/api/proxy/") && apiCalls.push(r.url()));
  await page.goto("/admin/masters/tenant");
  await expect(page.getByText("Forbidden")).toBeVisible();
  expect(apiCalls).toEqual([]);
});

for (const width of [320, 390]) {
  test(`mui5_t18 the Rules workspace does not overflow at ${width}px`, async ({ page }) => {
    await fakeMasters(page, { rows: rulesFixture() });
    await page.setViewportSize({ width, height: 800 });
    const grid = await openRules(page);
    const { by, offenders } = await pageOverflow(page);
    expect(by, offenders.join(" | ")).toBeLessThanOrEqual(0);
    await grid.getByRole("button", { name: "RULE-2" }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    expect((await pageOverflow(page)).by).toBeLessThanOrEqual(0);
  });
}

test("1354 screenshots: the Rules workspace, light, dark and 390 px (only with E2E_SHOTS)", async ({
  page,
}) => {
  const dir = process.env.E2E_SHOTS;
  test.skip(!dir, "E2E_SHOTS names the folder");
  mkdirSync(dir!, { recursive: true });
  await fakeMasters(page, { rows: rulesFixture() });
  const shoot = async (name: string, theme: "light" | "dark", width: number) => {
    await page.addInitScript(
      ([k, v]) => window.localStorage.setItem(k!, v!),
      ["sbam-admin-theme", theme],
    );
    await page.setViewportSize({ width, height: 900 });
    const grid = await openRules(page);
    await chip(page, /^All/).click();
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(dir!, `rules-workspace-${name}.png`) });
    await grid.getByRole("button", { name: "RULE-1" }).click();
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(dir!, `rules-editor-${name}.png`) });
    await page.keyboard.press("Escape");
  };
  await shoot("light", "light", 1280);
  await shoot("dark", "dark", 1280);
  await shoot("390", "light", 390);
});
