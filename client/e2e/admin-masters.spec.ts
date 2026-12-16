import { expect, test, type Page, type Route } from "@playwright/test";

import { fakeRulesApi } from "./admin-masters-fake";

// E3.10 Admin Masters. Like admin-projects.spec.ts, the API is faked at the proxy (`/api/proxy/api/v1/**`)
// on the default `next dev` project; a stack run (E2E_BASE_URL) exercises the real one.

const signInAs = async (page: Page, roles: string, baseURL: string) => {
  await page.context().addCookies([{ name: "sbam_dev_roles", value: roles, url: baseURL }]);
};

const json = (route: Route, body: unknown, status = 200) =>
  route.fulfill({
    status,
    contentType: status >= 400 ? "application/problem+json" : "application/json",
    body: JSON.stringify(body),
  });

const column = (header: string, field: string, description: string) => ({
  header,
  field,
  description,
});
const info = (
  master_type: string,
  tab: string,
  editable: boolean,
  columns: ReturnType<typeof column>[],
) => ({
  master_type,
  tab,
  editable,
  row_label_prefix: tab,
  columns,
  payload_schema: {},
});

const LAYOUT = {
  types: [
    info("ORGANIZATION", "Organization", true, [column("Org Name", "org_name", "Company Name")]),
    info("RULES", "Rules", true, [
      column("Domain Rule", "domain_rule", "Live Costing & Margin Price Break Sheet"),
      column("PCB Panelization", "pcb_panelization", "Base PCB Dimensions & Yields"),
      column("Misc", "misc", "Anything else"),
    ]),
    info("AGENTS", "Agents", true, [column("Agent Name", "agent_name", "Name of the Agent")]),
    info("SKILLS", "Skills", true, [column("Skill", "skill", "Skills required for the project")]),
    info("TOOLING", "Tooling", true, [column("Category", "category", "Add-on category")]),
    info("FILETYPE", "Filetype", false, [column("File Format", "file_format", "Input Filetype")]),
  ],
  readme: {
    title: "BuLLM - Admin Masters (BAM) - version 0.1",
    rows: [["1. STRUCTURE", null, null, null]],
  },
};

const RULE_BOM = {
  id: "0190f3a2-7b1c-7d4e-8f00-00000000e001",
  tenant_id: "0190f3a2-7b1c-7d4e-8f00-0000000000aa",
  project_id: null,
  master_type: "RULES",
  stable_id: "RULE-BOM",
  row_label: "Rule #2",
  status: "PROPOSED",
  source_kind: "ADMIN_ENTRY",
  version: 1,
  payload: {
    domain_rule: "RULE-BOM: EMS; Scrub BOM / CBOM. Policy: compare BOMs",
    misc: "Status: Proposed",
  },
  created_at: "2026-10-22T10:00:00Z",
  updated_at: "2026-10-22T10:00:00Z",
};

const FILETYPES = [1, 2, 3].map((n) => ({
  row_label: `Filetype #${n}`,
  file_format: [".cpp", ".pdf", ".msg"][n - 1],
  tier: n,
  purpose: "Expose native application logic",
  rag_ingestion: "Prebundle a parser",
  example: "https://example.test/file",
  mvp_enabled: n === 2,
  loader: n === 2 ? "pdf-text" : null,
  extensions: [],
  intent_class: "code",
  default_route: "knowledge",
}));

const report = (mode: string, applied: boolean) => ({
  mode,
  applied,
  sha256: `sha256:${"a".repeat(64)}`,
  tabs: [
    { name: "Organization", created: 0, updated: 0, unchanged: 0, missing: 0, errors: [] },
    { name: "Rules", created: 1, updated: 0, unchanged: 0, missing: 0, errors: [] },
    { name: "Filetype", created: 0, updated: 0, unchanged: 43, missing: 0, errors: [] },
  ],
  stable_ids: ["RULE-BOM"],
  statuses: { PROPOSED: 1 },
});

const PROJECT = {
  id: "0190f3a2-7b1c-7d4e-8f00-000000000001",
  tenant_id: "0190f3a2-7b1c-7d4e-8f00-0000000000aa",
  name: "Project 1",
  client_name: null,
  status: "ACTIVE",
  row_version: 1,
  created_at: "2026-10-14T10:00:00Z",
  updated_at: "2026-10-14T10:00:00Z",
};

const SCAN_ID = "0190f3a2-7b1c-7d4e-8f00-0000000005c1";
type ScanReply = { status?: number; body: unknown };

/**
 * The two upload routes answer 202 (#609): the reply the old synchronous route gave is kept and
 * served by GET /admin/masters/scans/{id}, RUNNING on the first poll, then DONE or FAILED.
 */
function scanned(route: Route, kind: "IMPORT" | "DOCUMENT", reply: ScanReply, polls: ScanPolls) {
  polls.reply = reply;
  polls.kind = kind;
  polls.count = 0;
  return json(route, { scan_id: SCAN_ID, kind, state: "QUEUED", run: {} }, 202);
}
type ScanPolls = { reply?: ScanReply; kind?: string; count: number };
function scanStatus(route: Route, polls: ScanPolls) {
  const reply = polls.reply ?? { body: {} };
  const failed = (reply.status ?? 200) >= 400;
  const at = "2026-11-23T10:00:00Z";
  const base = { scan_id: SCAN_ID, kind: polls.kind, created_at: at, updated_at: at };
  if (polls.count++ === 0) return json(route, { ...base, state: "RUNNING" });
  return json(route, {
    ...base,
    state: failed ? "FAILED" : "DONE",
    error: failed ? reply.body : null,
    import_report: !failed && polls.kind === "IMPORT" ? reply.body : null,
    document: !failed && polls.kind === "DOCUMENT" ? reply.body : null,
    created: polls.kind === "DOCUMENT" ? !failed : null,
  });
}

/** The masters API in memory; `onImport` answers POST /admin/masters/import by mode. */
async function fakeMasters(
  page: Page,
  onImport: (mode: string) => { status?: number; body: unknown },
) {
  const rules: unknown[] = [];
  const modes: string[] = [];
  const docs: Record<string, unknown>[] = []; // master documents (E3.11)
  const polls: ScanPolls = { count: 0 };
  await page.route("**/api/proxy/api/v1/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname.replace("/api/proxy/api/v1", "");
    if (path === "/admin/master-types") return json(route, LAYOUT);
    if (path === "/admin/filetypes") return json(route, FILETYPES);
    if (path === `/admin/projects/${PROJECT.id}`) return json(route, PROJECT);
    if (path === "/admin/masters/export") return route.fulfill({ body: "xlsx" });
    if (req.method() === "POST" && path === "/admin/masters/import") {
      const mode = /name="mode"\r\n\r\n([\w-]+)/.exec(req.postData() ?? "")?.[1] ?? "";
      modes.push(mode);
      const reply = onImport(mode);
      if (mode === "upsert" && (reply.status ?? 200) === 200) rules.push(RULE_BOM);
      return scanned(route, "IMPORT", reply, polls);
    }
    if (path === `/admin/masters/scans/${SCAN_ID}`) return scanStatus(route, polls);
    if (path.startsWith("/admin/master-documents")) return masterDocuments(route, docs, polls);
    if (await fakeRulesApi(route, path, rules as Parameters<typeof fakeRulesApi>[2])) return;
    if (path === "/admin/masters/RULES") return json(route, { items: rules, next_cursor: null });
    if (/^\/admin\/masters\/\w+$/.test(path)) return json(route, { items: [], next_cursor: null });
    return json(route, { title: "Not found", status: 404 }, 404);
  });
  return { modes };
}

const PARSE_STEPS = ["PENDING", "PARSING", "PARSED"];

/** In-memory master documents: a .png routes to Organization; each list read advances parsing. */
async function masterDocuments(route: Route, docs: Record<string, unknown>[], polls: ScanPolls) {
  const req = route.request();
  const url = new URL(req.url());
  const id = url.pathname.split("/master-documents/")[1];
  if (req.method() === "POST") {
    const name = /filename="([^"]+)"/.exec(req.postData() ?? "")?.[1] ?? "file";
    const doc = {
      id: "0190f3a2-7b1c-7d4e-8f00-00000000d001",
      project_id: null,
      title: name,
      filetype_row_label: "Filetype #31",
      intent_class: "Evidence / media",
      master_type: "ORGANIZATION",
      master_entry_id: null,
      route_source: "DEFAULT_BY_FILETYPE",
      sha256: `sha256:${"b".repeat(64)}`,
      size: 2048,
      scan_status: "CLEAN",
      parse_status: "PENDING",
      created_at: new Date().toISOString(),
    };
    docs.push(doc);
    return scanned(route, "DOCUMENT", { status: 201, body: doc }, polls);
  }
  const doc = docs.find((d) => d.id === id);
  if (req.method() === "PATCH" && doc) {
    if (req.headers()["if-match"] !== '"1"')
      return json(route, { title: "Stale", status: 412 }, 412);
    Object.assign(doc, req.postDataJSON(), { route_source: "ADMIN_OVERRIDE" });
    return json(route, doc);
  }
  if (doc) return route.fulfill({ json: doc, headers: { etag: '"1"' } });
  for (const d of docs) {
    const step = PARSE_STEPS.indexOf(String(d.parse_status));
    d.parse_status = PARSE_STEPS[Math.min(step + 1, PARSE_STEPS.length - 1)];
  }
  const type = url.searchParams.get("master_type");
  return json(route, { items: docs.filter((d) => !type || d.master_type === type) });
}

const WORKBOOK = {
  name: "BuLLM - Admin Masters (One Sheet) - Consolidated.xlsx",
  mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  buffer: Buffer.from("PK fake xlsx; the API is faked"),
};

async function chooseAndValidate(page: Page) {
  await page.getByRole("button", { name: "Import workbook" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.locator('input[type="file"]').setInputFiles(WORKBOOK);
  await dialog.getByRole("button", { name: "Validate" }).click();
  return dialog;
}

test("e3_10 FDE on /admin/masters gets Forbidden and no data request", async ({
  page,
  baseURL,
}) => {
  await signInAs(page, "sbam-fde", baseURL!);
  const apiCalls: string[] = [];
  page.on("request", (r) => r.url().includes("/api/proxy/") && apiCalls.push(r.url()));
  await page.goto("/admin/masters");
  await expect(page.getByText("Forbidden")).toBeVisible();
  expect(apiCalls).toEqual([]);
});

test("mui_9_t12 no README or Filetype tab; workbook buttons in the header; Export sends project_id", async ({
  page,
  baseURL,
}) => {
  await signInAs(page, "sbam-admin", baseURL!);
  await fakeMasters(page, () => ({ body: {} }));
  await page.goto("/admin/masters/tenant");
  await expect(page).toHaveURL(/\/admin\/masters\/tenant\/organization$/); // Organisations is the default
  await expect(page.getByRole("heading", { level: 1 })).toContainText("Organisations");
  await expect(page.getByRole("tab")).toHaveCount(0);
  await expect(page.getByText(LAYOUT.readme.title)).toHaveCount(0);
  await expect(page.getByRole("navigation", { name: "Masters" })).not.toContainText("Filetype");
  const head = page.locator(".ph-head");
  for (const name of [/Download template/, /Export/, /Import workbook/])
    await expect(head.getByRole("button", { name })).toBeVisible();

  const exported = page.waitForRequest((r) => r.url().includes("/admin/masters/export"));
  await page.goto(`/admin/masters/projects/${PROJECT.id}/skills`);
  await page
    .locator(".ph-head")
    .getByRole("button", { name: /Export/ })
    .click();
  expect(new URL((await exported).url()).searchParams.get("project_id")).toBe(PROJECT.id);
});

test("e3_10_t01 import: validate -> preview -> apply, then the entries are visible", async ({
  page,
  baseURL,
}) => {
  await signInAs(page, "sbam-admin", baseURL!);
  const { modes } = await fakeMasters(page, (mode) => ({ body: report(mode, mode === "upsert") }));
  await page.goto("/admin/masters/tenant/rules");
  await expect(page.getByText("No rules yet. Right-click to add one.")).toBeVisible({
    timeout: 45_000,
  });

  const dialog = await chooseAndValidate(page);
  await expect(dialog.getByText(/The workbook is valid/)).toBeVisible();
  await expect(dialog.getByRole("row", { name: /Rules\s+1/ })).toBeVisible();
  await dialog.getByRole("button", { name: "Apply" }).click();
  await expect(page.getByText("Imported: 1 created, 0 updated")).toBeVisible();
  await expect(dialog).toBeHidden();
  await expect(page.getByText(/RULE-BOM/).first()).toBeVisible(); // the rule, in the grid
  expect(modes).toEqual(["validate-only", "upsert"]);
});

test("e3_10_t02 reordered Skills columns: diff table, Apply disabled", async ({
  page,
  baseURL,
}) => {
  await signInAs(page, "sbam-admin", baseURL!);
  const { modes } = await fakeMasters(page, () => ({
    status: 422,
    body: {
      type: "about:blank",
      title: "The workbook does not have the Masters 0.3 structure",
      status: 422,
      detail: "Use the published template; columns and tabs are never mapped automatically.",
      code: "STRUCTURE_MISMATCH",
      errors: [
        {
          path: "Skills!row2:col1",
          message: "expected 'Documents', found 'RFQ / Inquiries'",
          diff: {
            tab: "Skills",
            expected: "Documents",
            actual: "RFQ / Inquiries",
            kind: "reordered",
          },
        },
        {
          path: "Skills!row2:col2",
          message: "expected 'RFQ / Inquiries', found 'Documents'",
          diff: {
            tab: "Skills",
            expected: "RFQ / Inquiries",
            actual: "Documents",
            kind: "reordered",
          },
        },
      ],
    },
  }));
  await page.goto("/admin/masters/tenant/skills"); // a deep link: no redirect racing the click
  const dialog = await chooseAndValidate(page);
  await expect(
    dialog.getByText("The workbook does not have the Masters 0.3 structure"),
  ).toBeVisible();
  await expect(dialog.getByText("reordered")).toHaveCount(2);
  await expect(dialog.getByRole("button", { name: "Apply" })).toBeDisabled();
  expect(modes).toEqual(["validate-only"]);
});

test("e3_11_t01 upload and route: Organization (Evidence / media), chips progress to PARSED", async ({
  page,
  baseURL,
}) => {
  await signInAs(page, "sbam-admin", baseURL!);
  await fakeMasters(page, () => ({ body: {} }));
  await page.goto("/admin/masters/tenant/documents");
  const panel = page.locator(".ph-body");
  await expect(panel.getByText(/No master documents yet/)).toBeVisible();
  await panel.locator('input[type="file"]').setInputFiles({
    name: "certification.png",
    mimeType: "image/png",
    buffer: Buffer.from("png"),
  });
  await expect(panel.getByText("Routed to Organization (Evidence / media)")).toBeVisible();
  const row = panel.getByRole("row", { name: /certification\.png/ });
  await expect(row.getByText("Evidence / media")).toBeVisible();
  await expect(row.getByText("Clean")).toBeVisible();
  await expect(row.getByText("PARSED")).toBeVisible({ timeout: 20_000 }); // polled every 5 s
});

test("e3_11_t02 override to Skills is persisted: reload shows Skills with ADMIN_OVERRIDE", async ({
  page,
  baseURL,
}) => {
  await signInAs(page, "sbam-admin", baseURL!);
  await fakeMasters(page, () => ({ body: {} }));
  await page.goto("/admin/masters/tenant/documents");
  const panel = page.locator(".ph-body");
  await panel.locator('input[type="file"]').setInputFiles({
    name: "certification.png",
    mimeType: "image/png",
    buffer: Buffer.from("png"),
  });
  await panel.getByRole("button", { name: "Change route of certification.png" }).click();
  // The route editor is a modal (portalled out of .ph-body), so its controls are scoped to the dialog.
  const dialog = page.getByRole("dialog", { name: "Change route of certification.png" });
  await dialog
    .getByRole("combobox", { name: "Master for certification.png" })
    .click({ force: true });
  await page.locator(".ant-select-item-option").filter({ hasText: "Skills" }).click();
  await dialog.getByRole("button", { name: "Save route" }).click();
  await expect(panel.getByText("ADMIN_OVERRIDE")).toBeVisible();

  await page.reload();
  const row = page.locator(".ph-body").getByRole("row", { name: /certification\.png/ });
  await expect(row.getByText("Skills", { exact: true })).toBeVisible();
  await expect(row.getByText("ADMIN_OVERRIDE")).toBeVisible();
});
