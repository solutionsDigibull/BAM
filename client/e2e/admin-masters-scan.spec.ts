import { mkdirSync } from "node:fs";
import { join } from "node:path";

import { expect, test, type Page, type Route } from "@playwright/test";

import { fakeMasters, json, openTab, signInAs } from "./admin-masters-fake";

// #609 (N02B-T21..T25): the Admin Masters import wizard and the document upload send `Prefer: respond-async`
// and a fresh Idempotency-Key, get 202 and poll GET /admin/masters/scans/{id} until DONE or FAILED. The API is
// faked at the proxy like admin-masters-grids.spec.ts. Screenshots: set E2E_SHOTS to a folder to write one per state.

const SCAN_ID = "0190f3a2-7b1c-7d4e-8f00-0000000005c1";
const AT = "2026-11-23T10:00:00Z";
const REPORT = {
  mode: "validate-only",
  applied: false,
  sha256: `sha256:${"a".repeat(64)}`,
  tabs: [{ name: "Rules", created: 1, updated: 0, unchanged: 0, missing: 0, errors: [] }],
  stable_ids: ["RULE-BOM"],
  statuses: { PROPOSED: 1 },
};
const DOC = {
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
  parse_status: "PENDING",
  created_at: AT,
};
const WORKBOOK = {
  name: "masters.xlsx",
  mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  buffer: Buffer.from("PK fake xlsx; the API is faked"),
};

type Fake = { posts: Record<string, string | undefined>[]; polls: () => number };

/**
 * Layers the scan routes over `fakeMasters`: the POST answers 202 (or `refuse`), the first two polls answer
 * QUEUED and RUNNING (so the progress shows), then the poll answers `finish`.
 */
async function fakeScan(
  page: Page,
  kind: "IMPORT" | "DOCUMENT",
  finish: Record<string, unknown>,
  refuse?: { status: number; body: unknown },
): Promise<Fake> {
  await fakeMasters(page);
  const posts: Fake["posts"] = [];
  let polls = 0;
  const postPath = kind === "IMPORT" ? "/admin/masters/import" : "/admin/master-documents";
  await page.route("**/api/proxy/api/v1/**", async (route: Route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname.replace("/api/proxy/api/v1", "");
    if (req.method() === "POST" && path === postPath) {
      const h = req.headers();
      posts.push({ prefer: h["prefer"], key: h["idempotency-key"] });
      if (refuse) return json(route, refuse.body, refuse.status);
      return json(route, { scan_id: SCAN_ID, kind, state: "QUEUED", run: {} }, 202);
    }
    if (path === `/admin/masters/scans/${SCAN_ID}`) {
      polls++;
      const base = { scan_id: SCAN_ID, kind, created_at: AT, updated_at: AT };
      if (polls <= 2) return json(route, { ...base, state: polls === 1 ? "QUEUED" : "RUNNING" });
      return json(route, { ...base, ...finish });
    }
    return route.fallback();
  });
  return { posts, polls: () => polls };
}

const shot = async (page: Page, name: string) => {
  const dir = process.env.E2E_SHOTS;
  if (!dir) return;
  mkdirSync(dir, { recursive: true });
  await page.screenshot({ path: join(dir, `${name}.png`) });
};

async function validate(page: Page) {
  await page.getByRole("button", { name: "Import workbook" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.locator('input[type="file"]').setInputFiles(WORKBOOK);
  await dialog.getByRole("button", { name: "Validate" }).click();
  return dialog;
}

const WORKING = /Waiting for a worker|Scanning and importing/;

test("n02b_t21 import: Prefer + a fresh key, progress while polling, then the report", async ({
  page,
  baseURL,
}) => {
  await signInAs(page, "sbam-admin", baseURL!);
  const fake = await fakeScan(page, "IMPORT", { state: "DONE", import_report: REPORT });
  await page.goto("/admin/masters/tenant/rules");
  const dialog = await validate(page);
  await expect(dialog.getByText(WORKING)).toBeVisible();
  await shot(page, "609-loading-progress");
  await expect(dialog.getByText(/The workbook is valid/)).toBeVisible({ timeout: 15_000 });
  await shot(page, "609-success");
  expect(fake.posts).toHaveLength(1);
  expect(fake.posts[0]!.prefer).toBe("respond-async");
  expect(fake.posts[0]!.key).toMatch(/^[0-9a-f-]{36}$/);
  const seen = fake.polls();
  await page.waitForTimeout(3_000);
  expect(fake.polls()).toBe(seen); // DONE: nothing polls any more
});

test("n02b_t22 a FAILED scan shows the problem detail and stops polling", async ({
  page,
  baseURL,
}) => {
  await signInAs(page, "sbam-admin", baseURL!);
  const fake = await fakeScan(page, "IMPORT", {
    state: "FAILED",
    error: {
      title: "Malware found",
      status: 422,
      code: "MALWARE",
      detail: "The file contains malware and was quarantined",
      correlation_id: "c1",
    },
  });
  await page.goto("/admin/masters/tenant/rules");
  const dialog = await validate(page);
  await expect(dialog.getByText("The file contains malware and was quarantined")).toBeVisible({
    timeout: 15_000,
  });
  await shot(page, "609-error");
  const seen = fake.polls();
  await page.waitForTimeout(3_000);
  expect(fake.polls()).toBe(seen);
});

test("n02b_t23 a 403 from the upload is shown as forbidden", async ({ page, baseURL }) => {
  await signInAs(page, "sbam-admin", baseURL!);
  await fakeScan(
    page,
    "IMPORT",
    {},
    {
      status: 403,
      body: {
        title: "Forbidden",
        status: 403,
        code: "FORBIDDEN",
        detail: "Only an Admin can import",
      },
    },
  );
  await page.goto("/admin/masters/tenant/rules");
  const dialog = await validate(page);
  await expect(dialog.getByText("Only an Admin can import")).toBeVisible();
  await shot(page, "609-forbidden");
});

test("n02b_t24 closing the wizard mid-scan stops the poll", async ({ page, baseURL }) => {
  await signInAs(page, "sbam-admin", baseURL!);
  const fake = await fakeScan(page, "IMPORT", { state: "DONE", import_report: REPORT });
  await page.goto("/admin/masters/tenant/rules");
  const dialog = await validate(page);
  await expect(dialog.getByText(WORKING)).toBeVisible();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toBeHidden();
  const seen = fake.polls();
  await page.waitForTimeout(3_000);
  expect(fake.polls()).toBe(seen);
});

test("n02b_t25 a document upload shows the scan's progress on its row, then where it was routed", async ({
  page,
  baseURL,
}) => {
  await signInAs(page, "sbam-admin", baseURL!);
  const fake = await fakeScan(page, "DOCUMENT", { state: "DONE", document: DOC, created: true });
  await page.goto("/admin/masters/tenant");
  await openTab(page, "Documents", false);
  await page.locator('input[type="file"]').setInputFiles({
    name: "certification.png",
    mimeType: "image/png",
    buffer: Buffer.from("png"),
  });
  await expect(page.getByText(WORKING)).toBeVisible();
  await page.getByText(WORKING).scrollIntoViewIfNeeded();
  await shot(page, "609-documents-progress");
  await expect(page.getByText("Routed to Organization (Evidence / media)")).toBeVisible({
    timeout: 15_000,
  });
  await page.getByText("Routed to Organization (Evidence / media)").scrollIntoViewIfNeeded();
  await shot(page, "609-documents-success");
  expect(fake.posts[0]!.prefer).toBe("respond-async");
});
