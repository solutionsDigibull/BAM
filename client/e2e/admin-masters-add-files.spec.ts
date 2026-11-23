import { expect, test, type Page } from "@playwright/test";

import { fakeMasters, json, pageOverflow, signInAs } from "./admin-masters-fake";

// #784 part 2: Add files (Source -> Permission -> Fetch -> Mapping, then validate-only and upsert), with the API
// faked at the proxy: the parse preview and full read, the bulk route and the master-documents upload.

test.use({ actionTimeout: 15_000 });
test.beforeEach(async ({ page, baseURL }) => {
  await signInAs(page, "sbam-admin", baseURL!);
});

const CSV = "Skill ID,Skill\nSK-10,Intake\nSK-11,Quote\n";
const sheet = (rows: number) => ({
  name: "skills",
  headers: ["Skill ID", "Skill"],
  rows: [
    { "Skill ID": "SK-10", Skill: "Intake" },
    { "Skill ID": "SK-11", Skill: "Quote" },
  ].slice(0, rows),
  row_count: 2,
  truncated: rows < 2,
});

/** The Add files routes on top of the masters fake; registered later, so they answer first. */
async function fakeAddFiles(page: Page, opts: { parse422?: boolean } = {}) {
  const log: { path: string; body?: unknown }[] = [];
  await fakeMasters(page);
  await page.route("**/api/proxy/api/v1/admin/masters/parse**", (route) => {
    const url = new URL(route.request().url());
    log.push({ path: `${url.pathname}${url.search}` });
    if (opts.parse422)
      return json(
        route,
        { title: "The file can't be read", status: 422, code: "CORRUPT", detail: "CSV: bad quote" },
        422,
      );
    const all = url.searchParams.get("rows") === "all";
    return json(route, {
      file_name: "skills.csv",
      file_format: "csv",
      sheets: [sheet(all ? 2 : 1)],
      warnings: [],
    });
  });
  await page.route("**/api/proxy/api/v1/admin/masters/SKILLS/bulk**", (route) => {
    const body = route.request().postDataJSON() as { mode: string };
    log.push({ path: new URL(route.request().url()).pathname, body });
    const upsert = body.mode === "upsert";
    return json(route, {
      master_type: "SKILLS",
      mode: body.mode,
      applied: upsert,
      created: ["SK-10"],
      skipped_exact: 0,
      conflicts: [{ row: 2, stable_id: "SK-11", fields: ["skill"] }],
      errors: [],
    });
  });
  // The upload answers 202 and the result is polled (#609): the scan is DONE on the first poll.
  const doc = {
    id: "0190f3a2-7b1c-7d4e-8f00-00000000d001",
    project_id: null,
    title: "spec.pdf",
    filetype_row_label: "Filetype #2",
    intent_class: "Specification",
    master_type: "RULES",
    master_entry_id: null,
    route_source: "DEFAULT_BY_FILETYPE",
    sha256: `sha256:${"a".repeat(64)}`,
    size: 4,
    scan_status: null,
    parse_status: "PENDING",
    created_at: new Date().toISOString(),
  };
  const scan = "0190f3a2-7b1c-7d4e-8f00-0000000005c1";
  await page.route("**/api/proxy/api/v1/admin/master-documents", (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    log.push({ path: "/admin/master-documents" });
    return json(route, { scan_id: scan, kind: "DOCUMENT", state: "QUEUED", run: {} }, 202);
  });
  await page.route(`**/api/proxy/api/v1/admin/masters/scans/${scan}`, (route) =>
    json(route, {
      scan_id: scan,
      kind: "DOCUMENT",
      state: "DONE",
      document: doc,
      created: true,
      created_at: doc.created_at,
      updated_at: doc.created_at,
    }),
  );
  return log;
}

const openAddFiles = async (page: Page) => {
  await page.goto("/admin/masters/tenant/organization");
  const nav = page.getByRole("navigation", { name: "Masters" });
  // On a phone the tree is in the NAVIGATE drawer
  if (page.viewportSize()!.width < 640)
    await page.getByRole("button", { name: "Open navigation" }).click({ timeout: 45_000 });
  await nav.getByRole("button", { name: "Add files" }).click({ timeout: 45_000 });
  return page.getByRole("dialog", { name: "Add files" });
};

const files = [
  { name: "skills.csv", mimeType: "text/csv", buffer: Buffer.from(CSV) },
  { name: "spec.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF") },
];

test("mui5_t26 happy path: a csv is mapped, checked and imported; a pdf is uploaded as a document", async ({
  page,
}) => {
  test.setTimeout(120_000);
  const log = await fakeAddFiles(page);
  const dialog = await openAddFiles(page);
  await dialog.getByLabel(/Choose files/).setInputFiles(files);
  await dialog.getByRole("button", { name: "Next" }).click();
  await expect(
    dialog.getByRole("list", { name: "Picked files" }).getByRole("listitem"),
  ).toHaveCount(2);
  await dialog.getByRole("button", { name: "Allow and fetch 2 files" }).click();
  const fetched = dialog.getByRole("list", { name: "Fetched files" });
  await expect(fetched.getByText("1 table read")).toBeVisible();
  await expect(fetched.getByText(/Uploaded · routed to RULES/)).toBeVisible();
  await dialog.getByRole("button", { name: "Review the mapping" }).click();
  await expect(dialog.getByText("1 table · 1 ready · 0 need mapping")).toBeVisible();
  await expect(dialog.getByText("100% match")).toBeVisible();
  await dialog.getByRole("button", { name: "Check 1 table" }).click();
  await expect(dialog.getByText(/Checked: 1 new \(nothing written yet\)/)).toBeVisible();
  await expect(
    dialog.getByText("Row 2: SK-11 exists with other values (skill): reported, not overwritten"),
  ).toBeVisible();
  await dialog.getByRole("button", { name: "Confirm import" }).click();
  await expect(dialog.getByText(/Imported: 1 new/)).toBeVisible();

  expect(log.map((l) => l.path.replace(/^\/api\/proxy\/api\/v1/, ""))).toEqual([
    "/admin/masters/parse?rows=preview",
    "/admin/master-documents",
    "/admin/masters/parse?rows=all",
    "/admin/masters/SKILLS/bulk",
    "/admin/masters/parse?rows=all",
    "/admin/masters/SKILLS/bulk",
  ]);
  const bodies = log.filter((l) => l.body).map((l) => l.body);
  const rows = [
    { skill_id: "SK-10", skill: "Intake" },
    { skill_id: "SK-11", skill: "Quote" },
  ];
  expect(bodies).toEqual([
    { mode: "validate-only", rows },
    { mode: "upsert", rows },
  ]);
});

test("mui5_t27 a parse 422 is shown inline on its file, and nothing is offered for mapping", async ({
  page,
}) => {
  await fakeAddFiles(page, { parse422: true });
  const dialog = await openAddFiles(page);
  await dialog.getByLabel(/Choose files/).setInputFiles(files[0]!);
  await dialog.getByRole("button", { name: "Next" }).click();
  await dialog.getByRole("button", { name: "Allow and fetch 1 file" }).click();
  const fetched = dialog.getByRole("list", { name: "Fetched files" });
  await expect(fetched.getByText("CSV: bad quote")).toBeVisible();
  await expect(fetched.getByText("Not read")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Review the mapping" })).toHaveCount(0);
});

test("mui5_t28 SharePoint and Google Drive are disabled, Not connected cards; no zip and no Onyx", async ({
  page,
}) => {
  await fakeAddFiles(page);
  const dialog = await openAddFiles(page);
  for (const name of ["SharePoint", "Google Drive"]) {
    const card = dialog.locator(".af-source", { hasText: name });
    await expect(card).toHaveAttribute("aria-disabled", "true");
    await expect(card).toContainText("Not connected");
  }
  await expect(dialog).toContainText("Zip archives are not supported yet");
  await expect(dialog).not.toContainText("Onyx");
  await expect(dialog.getByRole("button", { name: "Next" })).toBeDisabled(); // nothing picked yet
});

for (const width of [1440, 390]) {
  test(`mui5_t29 at ${width}px the Source step has no overlapping text (B6) and the page does not overflow`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    await fakeAddFiles(page);
    const dialog = await openAddFiles(page);
    await expect(dialog.getByText("Choose folder")).toBeVisible();
    const overlaps = await page.evaluate(() => {
      const els = [
        ...document.querySelectorAll<HTMLElement>(".af-step strong, .af-step span, .af-step p"),
      ].filter((e) => e.textContent?.trim() && e.getClientRects().length);
      const leaves = els.filter((e) => !els.some((o) => o !== e && e.contains(o)));
      const out: string[] = [];
      leaves.forEach((a, i) =>
        leaves.slice(i + 1).forEach((b) => {
          const r = a.getBoundingClientRect();
          const s = b.getBoundingClientRect();
          const x = Math.min(r.right, s.right) - Math.max(r.left, s.left);
          const y = Math.min(r.bottom, s.bottom) - Math.max(r.top, s.top);
          if (x > 1 && y > 1) out.push(`${a.textContent} / ${b.textContent}`);
        }),
      );
      return out;
    });
    expect(overlaps).toEqual([]);
    const { by: overflow, offenders } = await pageOverflow(page);
    expect(overflow, offenders.join(" | ")).toBeLessThanOrEqual(0);
  });
}
